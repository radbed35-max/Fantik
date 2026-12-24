"""Настоящие клиенты с подменённым транспортом: формат страниц как в FunPayAPI, сеть не нужна."""

import json

from integrations.funpay.live import BOT_MARK, FunPayError, LiveFunPay, match_lot
from integrations.provider.base import ProviderError
from integrations.provider.smm import SmmPanel
from scheduler.runner import Scheduler
from services.orders.service import find_link

NODE = "users-7-42"


class FakeSite:
    def __init__(self):
        self.last = 100
        self.user_id = 42
        self.messages = [{"id": 100, "author": 7, "html": '<div class="chat-msg-text">старое</div>'}]
        self.sales = ["OLD00001"]
        self.sent = []

    async def __call__(self, method, path, **kwargs):
        if path == "":
            return f'<body data-app-data="{{&quot;userId&quot;:{self.user_id},&quot;csrf-token&quot;:&quot;c&quot;}}">' 
        if path == "api/orders/get":
            number = json.loads(kwargs["data"])["order_uids"][0]
            return json.dumps({"status": "SUCCESS", "data": {number: {
                "status": "paid", "amount": 150, "currency": "rub", "chat": {"node_name": NODE},
                "buyer": {"name": "Ivan"}, "type_data": {"amount": 2}}}})
        if path.startswith("orders/trade"):
            return '<div class="user-link-name">me</div>' + "".join(
                f'<a class="tc-item info"><div class="tc-order">#{n}</div>'
                '<div class="order-desc"><div>Подписчики, Telegram, 2 шт.</div></div></a>' for n in self.sales)
        if path.startswith("chat/history"):
            return json.dumps({"chat": {"messages": self.messages}})
        objects = json.loads(kwargs["data"]["objects"])
        if kwargs["data"]["request"] != "False":
            self.sent.append(json.loads(kwargs["data"]["request"])["data"]["content"])
            return json.dumps({"response": {"error": None}, "objects": []})
        if objects[0]["type"] == "c-p-u":
            link = '<a href="https://funpay.com/lots/offer?id=5">лот</a>'
            return json.dumps({"objects": [{"type": "c-p-u", "data": {"html": {"desktop": link}}}]})
        html = (f'<a class="contact-item" data-name="{NODE}" data-node-msg="{self.last}">'
                '<div class="media-user-name">Ivan</div></a>')
        return json.dumps({"objects": [{"type": "chat_bookmarks", "data": {"html": html}}]})

    def say(self, author, text):
        self.last += 1
        self.messages.append({"id": self.last, "author": author, "html": f'<div class="chat-msg-text">{text}</div>'})


async def live(app):
    async def accepted(key):
        return None

    app.account.check = accepted
    await app.account.save("abc123def456ghi789jkl012mno345pq")
    site = FakeSite()
    client = LiveFunPay(app.db, app.account)
    client._request = site
    app.funpay = app.assistant.funpay = client
    app.db.run("INSERT INTO lots(id,title,price,service_id,quantity) VALUES('5','Подписчики, Telegram',150,'77',100)")
    return client, site


async def cycle(app, client):
    scheduler = Scheduler(app)
    client._orders_at = 0
    await scheduler.poll_once()
    await scheduler.drain()


async def test_old_history_is_ignored_and_new_message_gets_ai_reply(app, llm):
    client, site = await live(app)
    app.db.set("draft_only", "0")
    await cycle(app, client)
    assert not site.sent and not app.db.all("SELECT * FROM orders")
    site.say(7, "сколько стоит?")
    llm.answer = "Цена лота 150 ₽."
    await cycle(app, client)
    await cycle(app, client)
    assert site.sent == [BOT_MARK + "Цена лота 150 ₽."]


async def test_paid_order_asks_link_then_boosts_once(app):
    client, site = await live(app)
    await cycle(app, client)
    site.sales.append("NEW00002")
    await cycle(app, client)
    assert app.db.one("SELECT status FROM orders")["status"] == "waiting" and "ссылку" in site.sent[-1]
    assert not app.provider.orders
    site.say(7, "вот: t.me/my_channel.")
    await cycle(app, client)
    await cycle(app, client)
    order = app.db.one("SELECT * FROM orders")
    assert (order["status"], order["link"], order["quantity"]) == ("in_progress", "https://t.me/my_channel", 200)
    assert len(app.provider.orders) == 1


async def test_refunded_order_is_not_sent_to_provider(app):
    client, site = await live(app)
    await cycle(app, client)
    site.sales.append("NEW00002")
    await cycle(app, client)

    async def refunded(order_id):
        return False

    client.is_paid = refunded
    site.say(7, "https://t.me/channel")
    await cycle(app, client)
    assert app.db.one("SELECT status FROM orders")["status"] == "closed" and not app.provider.orders


def test_lot_match_and_links():
    lots = [{"id": "1", "title": "Лайки"}, {"id": "2", "title": "Лайки, VK"}, {"id": "3", "title": "Дубль"},
            {"id": "4", "title": "Дубль"}]
    assert match_lot("Лайки, VK, 3 шт.", lots) == "2"
    assert match_lot("Дубль", lots) == "" and match_lot("Лайкин", lots) == ""
    assert find_link("смотри https://funpay.com/x и http://vk.com/id1!") == "https://vk.com/id1"
    assert find_link("привет, mail@site.com/ нет") == ""


async def test_panel_protocol(app):
    panel = SmmPanel("", "")
    assert not panel.configured
    try:
        await panel.create_order("1", "https://t.me/c", 10, "A")
    except ProviderError:
        pass
    else:
        raise AssertionError("без настроек заказ не должен уходить")
    panel = SmmPanel("https://panel.example/api/v2", "k")
    answers = {"add": {"order": 9}, "status": {"status": "Partial", "charge": "1.5", "currency": "RUB"}}

    async def call(action, **params):
        return answers[action]

    panel._call = call
    assert await panel.create_order("1", "https://t.me/c", 10, "A") == "9"
    result = await panel.status("9")
    assert (result.state, result.cost) == ("failed", 1.5)


async def test_service_search_and_binding(app):
    from bot.panel import Panel

    async def services():
        return {"634": {"service": 634, "name": "Telegram подписчики", "rate": "5", "min": 10, "max": 1000,
                        "category": "Telegram"}}

    app.provider.services = services
    panel = Panel(app, Scheduler(app))
    await panel.input("lot_service:1")
    text, _ = await panel.text_input("telegram подписчики")
    assert "634" in text and panel.pending == ("lot_service", "1")
    text, _ = await panel.text_input("634 5000")
    assert "от 10 до 1000" in text
    text, _ = await panel.text_input("634 100")
    assert "услуга 634" in text and panel.pending is None


async def test_broken_sales_page_does_not_block_chats_and_error_is_shown(app, llm):
    client, site = await live(app)
    app.db.set("draft_only", "0")

    async def request(method, path, **kwargs):
        if path.startswith("orders/trade"):
            return "<html></html>"
        return await site(method, path, **kwargs)

    client._request = request
    await cycle(app, client)
    site.say(7, "привет")
    await cycle(app, client)
    assert len(site.sent) == 1

    async def refused(method, path, **kwargs):
        raise FunPayError("runner/: HTTP 400")

    client._request = refused
    await cycle(app, client)
    assert "HTTP 400" in client.name


async def test_rejected_key_is_reported(app):
    client, site = await live(app)
    site.user_id = 0
    await cycle(app, client)
    assert "не принял golden_key" in client.name and not site.sent

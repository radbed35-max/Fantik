"""Прогон настоящего диспетчера aiogram с поддельной сессией Telegram."""

import datetime

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import DeleteMessage
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from bot.panel import Panel, build_dispatcher
from integrations.funpay.base import Event
from integrations.funpay.session import Account
from scheduler.runner import Scheduler

OWNER = 6620385107
GOLDEN = "abc123def456ghi789jkl012mno345pq"


async def logged_in(key):
    return Account(42, "Seller")


class Session(BaseSession):
    def __init__(self):
        super().__init__()
        self.requests = []

    async def make_request(self, bot, method, timeout=None):
        self.requests.append(method)
        return True

    async def stream_content(self, *args, **kwargs):
        yield b""

    async def close(self):
        pass


class Client:
    def __init__(self, app):
        self.session = Session()
        self.bot = Bot("123:test", session=self.session)
        self.dispatcher = build_dispatcher(app, Scheduler(app))
        self.n = 0

    def message(self, text, user_id):
        return Message(message_id=1, date=datetime.datetime.now(), chat=Chat(id=user_id, type="private"),
                       from_user=User(id=user_id, is_bot=False, first_name="u"), text=text)

    async def feed(self, *, text=None, data=None, user_id=OWNER):
        self.n += 1
        before = len(self.session.requests)
        if data:
            query = CallbackQuery(id=str(self.n), chat_instance="x", data=data, message=self.message("m", user_id),
                                  from_user=User(id=user_id, is_bot=False, first_name="u"))
            update = Update(update_id=self.n, callback_query=query)
        else:
            update = Update(update_id=self.n, message=self.message(text, user_id))
        await self.dispatcher.feed_update(self.bot, update)
        return [r for r in self.session.requests[before:] if getattr(r, "text", None)]

    async def screen(self, **kw):
        reply = (await self.feed(**kw))[-1]
        return reply.text, [b.callback_data for row in reply.reply_markup.inline_keyboard for b in row]


async def test_strangers_are_ignored(app):
    client = Client(app)
    assert not await client.feed(text="/start", user_id=1)
    assert not await client.feed(data="t:emergency_stop", user_id=1)
    assert not client.session.requests and not app.db.flag("emergency_stop")


async def test_every_button_has_a_working_handler(app):
    client = Client(app)
    await app.orders.on_paid(Event(
        "e", "order_paid", "c1", "Иван", lot_id="1", order_id="A1", params={"link": "https://t.me/c"}))
    app.provider.lose_response = True
    await app.orders.on_paid(Event(
        "e2", "order_paid", "c1", "Иван", lot_id="1", order_id="A2", params={"link": "https://t.me/c"}))
    await app.assistant.on_message(Event(
        "m", "message", "c2", "Пётр", text="Сколько стоит?", lot_id="1"))
    app.db.run("INSERT INTO kb(topic,text) VALUES('timing','сутки')")
    app.account.check = logged_in
    await app.account.save(GOLDEN)

    async def fetch(path):
        return "<body data-app-data>"

    app.lot_sync.fetch = fetch
    for n in range(10):  # чтобы появились кнопки страниц
        app.db.run("INSERT INTO lots(id,title) VALUES(?,?)", f"p{n}", f"Лот {n}")
    seen, queue = set(), ["home"]
    while queue:
        data = queue.pop()
        if data in seen:
            continue
        seen.add(data)
        assert len(data.encode()) <= 64
        name = data.split(":")[0]
        assert name == "t" or name in Panel.ROUTES, data
        text, buttons = await client.screen(data=data)
        assert text
        queue += buttons
    reached = {d.split(":")[0] for d in seen}
    assert set(Panel.ROUTES) | {"t"} <= reached, set(Panel.ROUTES) - reached


async def test_text_flows(app):
    client = Client(app)
    assert "Работает" in (await client.screen(text="/start"))[0]

    async def enter(button, text):
        await client.screen(data=button)
        return (await client.screen(text=text))[0]

    assert "Новый" in await enter("input:lot_add", "2 | Новый | 10,5 | опис")
    assert "Не получилось" in await enter("input:lot_interval:2", "abc")
    await client.screen(text="30")
    assert app.db.one("SELECT interval_min FROM lots WHERE id='2'")[0] == 30
    await enter("input:lot_service:2", "5 100")
    await enter("input:kb_add:timing", "lot:2 За сутки")
    assert "Ответ ИИ" in await enter("input:test_ai", "lot:1 сколько стоит?")
    assert not app.funpay.sent
    assert "Диалоги" in await enter("input:sim_message", "lot:1 сколько стоит?")
    assert "Заказы" in await enter("input:sim_order", "2 https://t.me/c 100 150")
    assert len(app.provider.orders) == 1
    await enter("input:reply:1", "Добрый день")
    assert app.funpay.sent[-1][1] == "Добрый день"


def deleted(client):
    return sum(isinstance(r, DeleteMessage) for r in client.session.requests)


async def test_golden_key_is_entered_checked_and_removed_from_chat(app):
    client = Client(app)
    app.account.check = logged_in
    await client.screen(data="input:golden_key")
    text, _ = await client.screen(text=GOLDEN)
    assert "Seller (ID 42)" in text and GOLDEN not in text and deleted(client) == 1
    assert app.account.key() == GOLDEN
    assert all(GOLDEN not in str(tuple(row)) for row in app.db.all("SELECT * FROM settings"))
    await client.screen(data="golden_del")
    assert not app.account.saved


async def test_stray_key_is_deleted_and_bad_input_rejected(app):
    client = Client(app)
    await client.screen(text=GOLDEN)  # например, после перезапуска
    assert deleted(client) == 1 and not app.account.saved
    await client.screen(data="input:golden_key")
    text, _ = await client.screen(text="не ключ")
    assert "Не получилось" in text and deleted(client) == 2 and not app.account.saved

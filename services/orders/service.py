"""Жизненный цикл заказа с защитой от повторной платной отправки."""

import re
import time

from database.db import Database
from integrations.funpay.base import Event
from integrations.provider.base import Provider, ProviderError
from services.assistant import Assistant
from services.notify import Notifier

STATUS_NAMES = {
    "new": "🆕 новый", "waiting": "🔗 ждёт ссылку", "sending": "📤 отправляется", "in_progress": "⏳ выполняется",
    "completed": "✅ выполнен", "failed": "❌ ошибка", "unknown": "❓ неизвестный исход",
    "attention": "⚠️ нужна проверка", "closed": "🗄 закрыт",
}
LINK_RE = re.compile(r"^https://[^\s/]+\.[^\s/]+(/\S*)?$")
MAX_QUANTITY = 1_000_000
ANY_LINK = re.compile(
    r"https?://[^\s<>\"]+|(?<![\w.@/])(?:[a-z0-9-]+\.)+(?:com|me|ru|net|org|tv|be|cc|io|gg|ly)/[^\s<>\"]+", re.I)
ASK_LINK = "Спасибо за заказ! Пришлите одним сообщением ссылку (https://…), на которую нужно выполнить заказ."


def find_link(text: str) -> str:
    """Первая ссылка из сообщения покупателя в виде https://…, кроме ссылок на сам FunPay."""
    for link in ANY_LINK.findall(text or ""):
        link = re.sub(r"^(http://|https://)?", "https://", link.rstrip(".,;:!?)»"), flags=re.I)
        if LINK_RE.match(link) and "funpay.com" not in link.lower():
            return link
    return ""


class Orders:
    def __init__(self, db: Database, provider: Provider, assistant: Assistant, notify: Notifier):
        self.db, self.provider, self.assistant, self.notify = db, provider, assistant, notify

    def get(self, order_id: int):
        return self.db.one("SELECT * FROM orders WHERE id=?", order_id)

    def set_status(self, order_id: int, status: str, note: str = "", **fields) -> None:
        now = time.time()
        columns = {"status": status, "updated": now, "error": note, **fields}
        sets = ",".join(f"{name}=?" for name in columns)
        self.db.run(f"UPDATE orders SET {sets} WHERE id=?", *columns.values(), order_id)
        self.db.run("INSERT INTO order_history(order_id,status,note,ts) VALUES(?,?,?,?)", order_id, status, note, now)

    async def on_paid(self, event: Event) -> None:
        self.assistant.remember(event)
        now = time.time()
        quantity = str(event.params.get("quantity", "")).strip()
        lot = self.db.one("SELECT * FROM lots WHERE id=?", event.lot_id)
        if not quantity and lot and lot["quantity"]:
            # quantity лота — за одну купленную штуку
            quantity = str(int(lot["quantity"] * float(event.params.get("amount", 1))))
        cur = self.db.run(
            "INSERT OR IGNORE INTO orders(funpay_id,chat_id,buyer,lot_id,link,quantity,status,price,created,updated) "
            "VALUES(?,?,?,?,?,?,'new',?,?,?)",
            event.order_id, event.chat_id, event.buyer, event.lot_id, find_link(str(event.params.get("link", ""))),
            int(quantity) if quantity.isdecimal() else None, event.price, now, now,
        )
        if cur.rowcount != 1:
            return  # повторная доставка того же заказа
        await self.notify("order", f"🛒 Новый заказ {event.order_id} от {event.buyer}, лот {event.lot_id}")
        await self.execute(cur.lastrowid)

    def problem(self, order, lot) -> str:
        if not lot or not lot["service_id"]:
            return "лот не привязан к услуге поставщика"
        if not order["quantity"] or not 0 < order["quantity"] <= MAX_QUANTITY:
            return "не задано корректное количество"
        return ""

    async def take_link(self, event: Event) -> bool:
        """Ссылка от покупателя для заказа, который её ждёт. True — сообщение обработано."""
        order = self.db.one("SELECT * FROM orders WHERE chat_id=? AND status='waiting' ORDER BY id", event.chat_id)
        link = find_link(event.text)
        if not order or not link:
            return False
        claimed = self.db.run("UPDATE orders SET status='new', link=? WHERE id=? AND status='waiting'", link, order["id"])
        if claimed.rowcount == 1:
            self.set_status(order["id"], "new", "получена ссылка")
            await self.execute(order["id"])
        return True

    async def execute(self, order_id: int) -> None:
        if not self.db.active("mod_orders"):
            return  # заказ останется «новым» и запустится после включения
        order = self.get(order_id)
        if not order or order["status"] != "new":
            return
        lot = self.db.one("SELECT * FROM lots WHERE id=?", order["lot_id"])
        if problem := self.problem(order, lot):
            self.set_status(order_id, "attention", problem)
            await self.notify("provider", f"⚠️ Заказ {order['funpay_id']}: {problem}")
            return
        if not LINK_RE.match(order["link"] or ""):
            self.set_status(order_id, "waiting", "ждём ссылку от покупателя")
            await self.tell_buyer(order, ASK_LINK)
            await self.notify("execution", f"🔗 Заказ {order['funpay_id']}: запросил у покупателя ссылку")
            return
        try:
            paid = await self.assistant.funpay.is_paid(order["funpay_id"])
        except Exception as error:
            self.db.log("error", "funpay", f"заказ {order['funpay_id']}: не проверен ({type(error).__name__})")
            return  # останется «новым», повторим позже
        if not paid:
            self.set_status(order_id, "closed", "на FunPay заказ уже не оплачен (возврат или закрыт)")
            await self.notify("provider", f"⚠️ Заказ {order['funpay_id']} уже не оплачен, накрутку не запускаю")
            return
        # Атомарный захват: только один обработчик получит rowcount == 1.
        claimed = self.db.run("UPDATE orders SET status='sending' WHERE id=? AND status='new'", order_id)
        if claimed.rowcount != 1:
            return
        self.set_status(order_id, "sending")
        try:
            provider_id = await self.provider.create_order(
                lot["service_id"], order["link"], order["quantity"], order["funpay_id"]
            )
        except ProviderError as error:
            self.set_status(order_id, "failed", str(error)[:300])
            await self.notify("provider", f"❌ Заказ {order['funpay_id']}: поставщик отклонил — {error}")
            return
        except Exception as error:
            self.set_status(order_id, "unknown", f"исход неизвестен: {type(error).__name__}")
            await self.notify(
                "provider",
                f"❓ Заказ {order['funpay_id']}: неизвестно, создан ли он у поставщика. Повторно не отправляю. "
                "Откройте карточку и нажмите «Сверить».",
            )
            return
        self.set_status(order_id, "in_progress", provider_id=provider_id)
        await self.notify("execution", f"▶️ Заказ {order['funpay_id']} запущен ({provider_id})")
        await self.tell_buyer(order, "Ваш заказ запущен в работу.")

    async def tell_buyer(self, order, text: str) -> None:
        if not self.db.active("mod_messages"):
            return
        try:
            await self.assistant.send(order["chat_id"], text, "bot")
        except Exception as error:
            self.db.log("error", "funpay", f"заказ {order['funpay_id']}: сообщение не отправлено ({type(error).__name__})")

    async def reconcile(self, order_id: int) -> str:
        order = self.get(order_id)
        if not order or order["status"] != "unknown":
            return "Сверка нужна только для неизвестного исхода"
        try:
            provider_id = await self.provider.find_by_ref(order["funpay_id"])
        except ProviderError as error:
            return str(error)
        except Exception as error:
            return f"Поставщик не ответил: {type(error).__name__}"
        if not provider_id:
            return "У поставщика заказ не найден. Проверьте вручную перед повтором."
        self.set_status(order_id, "in_progress", provider_id=provider_id)
        return "Заказ найден у поставщика, отслеживаю"

    async def retry(self, order_id: int) -> str:
        """Ручной повтор. Для неизвестного исхода сначала ищем первую операцию."""
        order = self.get(order_id)
        if not order or order["status"] not in ("failed", "attention", "unknown", "new"):
            return "Этот заказ нельзя повторить"
        if order["provider_id"]:
            return "У поставщика уже есть этот заказ, повтор запрещён"
        if order["status"] == "unknown":
            try:
                found = await self.provider.find_by_ref(order["funpay_id"])
            except ProviderError as error:
                return f"Не могу проверить первую отправку: {error}"
            except Exception as error:
                return f"Не могу проверить первую отправку: {type(error).__name__}"
            if found:
                self.set_status(order_id, "in_progress", provider_id=found)
                return "Заказ уже есть у поставщика, повторно не отправлял"
        if not self.db.active("mod_orders"):
            return "Обработка заказов выключена"
        current = self.get(order_id)
        if current["status"] != order["status"]:
            return "Статус уже изменился"
        self.set_status(order_id, "new")
        await self.execute(order_id)
        return f"Результат: {STATUS_NAMES[self.get(order_id)['status']]}"

    async def recover(self) -> None:
        """После перезапуска: прерванная отправка не повторяется, ждавшие заказы запускаются."""
        for order in self.db.all("SELECT * FROM orders WHERE status='sending'"):
            self.set_status(order["id"], "unknown", "перезапуск во время отправки")
            await self.notify("provider", f"❓ Заказ {order['funpay_id']}: перезапуск во время отправки, нужна сверка")

    async def process_new(self) -> None:
        for order in self.db.all("SELECT id FROM orders WHERE status='new'"):
            await self.execute(order["id"])

    async def check_statuses(self) -> None:
        for order in self.db.all("SELECT * FROM orders WHERE status='in_progress'"):
            try:
                result = await self.provider.status(order["provider_id"])
            except Exception as error:
                self.db.log("error", "provider", f"статус {order['funpay_id']}: {type(error).__name__}")
                continue
            current = self.get(order["id"])
            if current["status"] != "in_progress":
                continue
            if result.state == "completed":
                self.set_status(order["id"], "completed", cost=result.cost)
                await self.notify("execution", f"✅ Заказ {order['funpay_id']} выполнен")
                await self.tell_buyer(order, "Заказ выполнен. Если всё в порядке, будем благодарны за отзыв.")
            elif result.state == "failed":
                self.set_status(order["id"], "failed", "поставщик сообщил об ошибке", cost=result.cost)
                await self.notify("provider", f"❌ Заказ {order['funpay_id']}: поставщик сообщил об ошибке")

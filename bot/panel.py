"""Telegram-панель. Только отображение и ввод: логика живёт в services/."""

import time
import uuid

from aiogram import BaseMiddleware, Dispatcher
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from services.ai_guard.guard import TOPIC_NAMES
from services.funpay_account import looks_like_key
from services.orders.service import STATUS_NAMES

TONE = {"neutral": "нейтральный", "friendly": "дружелюбный", "business": "деловой"}
LENGTH = {"short": "коротко", "normal": "обычно"}
SALES = {"low": "низкая", "moderate": "умеренная"}
CHOICES = {"tone": TONE, "length": LENGTH, "sales": SALES}
NOTIFICATIONS = {
    "n_order": "Заказы и отзывы", "n_message": "Сообщения", "n_execution": "Выполнение",
    "n_provider": "Ошибки поставщика", "n_handover": "Передача диалога",
    "n_raise": "Поднятие лотов", "n_connection": "Соединение",
}
TOGGLES = {"emergency_stop", "mod_orders", "mod_messages", "mod_lots", "lot_sync",
           "auto_replies", "reply_presale", "reply_orders", "draft_only", *NOTIFICATIONS}
KB_TOPICS = {**{k: v for k, v in TOPIC_NAMES.items() if k not in ("greeting", "status")}, "general": "общее"}
PAGE = 8

PROMPTS = {
    "profile": "Отправьте ссылку на свой профиль FunPay, например https://funpay.com/users/123456/",
    "golden_key": (
        "Отправьте golden_key одним сообщением. Я сразу удалю его из чата.\n\n"
        "Где взять: войдите на funpay.com в браузере → инструменты разработчика → Application (Хранилище) → "
        "Cookies → funpay.com → golden_key.\n\n"
        "⚠️ Этот ключ даёт полный доступ к аккаунту FunPay. Никому другому его не передавайте."
    ),
    "test_ai": "Напишите вопрос покупателя. Можно начать с ID лота: «lot:123 сколько стоит?». Покупателю ничего не уйдёт.",
    "kb_add": "Напишите утверждённый факт. Для конкретного лота начните с его ID: «lot:123 Выполняем за 24 часа».",
    "reply": "Напишите ответ покупателю одним сообщением.",
    "lot_add": "Новый лот одной строкой:\nID | название | цена | описание",
    "lot_interval": "Интервал поднятия в минутах (целое число, 0 — убрать).",
    "lot_service": (
        "Отправьте ID услуги и количество за 1 купленную штуку через пробел, например: 634 1000.\n"
        "Чтобы найти ID, отправьте слова для поиска, например: telegram подписчики.\n"
        "«-» отключает автонакрутку этого лота."
    ),
    "sim_message": "Тест: напишите сообщение от покупателя. Можно начать с «lot:ID ».",
    "sim_order": "Тест: ID лота, ссылка, количество, цена через пробел.\nНапример: 123 https://t.me/channel 100 150",
}


def cut(text: str, size: int) -> str:
    return text if len(text) <= size else text[: size - 1] + "…"


def split_lot(text: str) -> tuple[str, str]:
    if text.startswith("lot:"):
        head, _, rest = text[4:].partition(" ")
        return head, rest.strip()
    return "", text


def keyboard(rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=cut(text, 60), callback_data=data) for text, data in row] for row in rows
    ])


HOME = [("🏠 Меню", "home")]


def mark(value: bool) -> str:
    return "✅" if value else "⬜️"


class Panel:
    def __init__(self, app, scheduler):
        self.app, self.db, self.scheduler = app, app.db, scheduler
        self.pending: tuple[str, str] | None = None

    def switch(self, key: str, title: str):
        return (f"{mark(self.db.flag(key))} {title}", f"t:{key}")

    # ---------- экраны: возвращают (текст, строки кнопок) ----------

    async def home(self, _=""):
        count = lambda sql: self.db.one(sql)[0]
        stop = "🛑 АВАРИЙНАЯ ОСТАНОВКА" if self.db.flag("emergency_stop") else "🟢 Работает"
        llm = "ключ задан" if self.app.llm.configured else "нет LLM_API_KEY"
        mode = "только черновики" if self.db.flag("draft_only") else "отправка покупателям"
        text = (
            f"{stop}\n\nАккаунт FunPay: {self.app.account.state}\n"
            f"Заказы и сообщения FunPay: {self.app.funpay.name}\nПоставщик: {self.app.provider.name}\n"
            f"ИИ: {llm}; режим: {mode}\n\n"
            f"Заказов в работе: {count('SELECT COUNT(*) FROM orders WHERE status IN (\"new\",\"waiting\",\"sending\",\"in_progress\")')}\n"
            f"Требуют внимания: {count('SELECT COUNT(*) FROM orders WHERE status IN (\"failed\",\"unknown\",\"attention\")')}\n"
            f"Переданных диалогов: {count('SELECT COUNT(*) FROM dialogs WHERE handed=1')}\n"
            f"Черновиков: {count('SELECT COUNT(*) FROM drafts WHERE status=\"pending\"')}"
        )
        return text, [
            [("📦 Заказы", "orders"), ("💬 Диалоги", "dialogs")],
            [("🤖 Автоответы и ИИ", "ai"), ("🔌 Услуги", "services")],
            [("📈 Лоты", "lots"), ("📊 Статистика", "stats")],
            [("🔔 Уведомления", "notify"), ("🧾 Журнал", "logs")],
            [("⚙️ Настройки", "settings"), ("🔄 Обновить", "home")],
        ]

    async def orders(self, arg=""):
        offset = int(arg or 0)
        rows = self.db.all("SELECT * FROM orders ORDER BY id DESC LIMIT ? OFFSET ?", PAGE + 1, offset)
        buttons = [[(f"{STATUS_NAMES[o['status']]} · {o['funpay_id']} · {o['buyer']}", f"order:{o['id']}")]
                   for o in rows[:PAGE]]
        nav = []
        if offset:
            nav.append(("⬅️", f"orders:{max(0, offset - PAGE)}"))
        if len(rows) > PAGE:
            nav.append(("➡️", f"orders:{offset + PAGE}"))
        return ("📦 Заказы" if rows else "📦 Заказов пока нет"), buttons + ([nav] if nav else []) + [HOME]

    async def order(self, arg):
        o = self.app.orders.get(int(arg))
        if not o:
            return "Заказ не найден", [[("⬅️ Заказы", "orders")]]
        history = "\n".join(
            f"{time.strftime('%d.%m %H:%M', time.localtime(h['ts']))} {STATUS_NAMES[h['status']]} {h['note']}"
            for h in self.db.all("SELECT * FROM order_history WHERE order_id=? ORDER BY id DESC LIMIT 8", o["id"])
        )
        text = (
            f"Заказ {o['funpay_id']}\n{STATUS_NAMES[o['status']]}\nПокупатель: {o['buyer']}\nЛот: {o['lot_id']}\n"
            f"Ссылка: {o['link'] or '—'}\nКоличество: {o['quantity'] or '—'}\n"
            f"Цена: {o['price'] if o['price'] is not None else 'нет данных'}\n"
            f"ID у поставщика: {o['provider_id'] or '—'}\n{o['error']}\n\nИстория:\n{history}"
        )
        buttons = []
        if o["status"] == "unknown":
            buttons.append([("🔍 Сверить с поставщиком", f"reconcile:{o['id']}")])
        if o["status"] in ("new", "failed", "attention", "unknown") and not o["provider_id"]:
            question = "🔁 Отправить поставщику"
            buttons.append([(question, f"ask_retry:{o['id']}")])
        if o["status"] != "closed":
            buttons.append([("🗄 Закрыть вручную", f"close:{o['id']}")])
        return text, buttons + [[("⬅️ Заказы", "orders")], HOME]

    async def ask_retry(self, arg):
        return ("Отправить заказ поставщику ещё раз? Это может быть платная операция.",
                [[("Да, отправить", f"retry:{arg}"), ("Отмена", f"order:{arg}")]])

    async def retry(self, arg):
        note = await self.app.orders.retry(int(arg))
        text, buttons = await self.order(arg)
        return f"{note}\n\n{text}", buttons

    async def reconcile(self, arg):
        note = await self.app.orders.reconcile(int(arg))
        text, buttons = await self.order(arg)
        return f"{note}\n\n{text}", buttons

    async def close(self, arg):
        o = self.app.orders.get(int(arg))
        if o and o["status"] not in ("closed", "sending"):
            self.app.orders.set_status(o["id"], "closed", "закрыт владельцем")
        return await self.order(arg)

    async def dialogs(self, arg=""):
        where = "WHERE handed=1" if arg == "handed" else ""
        rows = self.db.all(f"SELECT * FROM dialogs {where} ORDER BY updated DESC LIMIT 20")
        buttons = [[(f"{'🙋' if d['handed'] else '💬'} {d['buyer']}", f"dialog:{d['id']}")] for d in rows]
        return ("💬 Диалоги" if rows else "💬 Диалогов нет"), buttons + [
            [("🙋 Переданные мне", "dialogs:handed"), ("Все", "dialogs")],
            [("📝 Черновики", "drafts")], HOME,
        ]

    async def dialog(self, arg):
        d = self.db.one("SELECT * FROM dialogs WHERE id=?", int(arg))
        if not d:
            return "Диалог не найден", [[("⬅️ Диалоги", "dialogs")]]
        messages = self.db.all("SELECT * FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT 10", d["chat_id"])
        names = {"bot": "🤖 Бот", "owner": "Вы"}
        body = "\n".join(f"{names.get(m['author'], m['author'])}: {cut(m['text'], 250)}" for m in reversed(messages))
        state = f"🙋 Передан вам: {d['reason']}" if d["handed"] else "🤖 Отвечает бот (по настройкам)"
        toggle = ("🤖 Вернуть боту", f"release:{arg}") if d["handed"] else ("🙋 Взять себе", f"take:{arg}")
        return f"{d['buyer']}\n{state}\n\n{body}", [
            [("✍️ Ответить", f"input:reply:{arg}"), toggle],
            [("🔄 Обновить", f"dialog:{arg}"), ("⬅️ Диалоги", "dialogs")], HOME,
        ]

    async def take(self, arg):
        self.db.run("UPDATE dialogs SET handed=1, reason='взят вручную' WHERE id=?", int(arg))
        return await self.dialog(arg)

    async def release(self, arg):
        self.db.run("UPDATE dialogs SET handed=0, reason='' WHERE id=?", int(arg))
        return await self.dialog(arg)

    async def drafts(self, _=""):
        d = self.db.one("SELECT * FROM drafts WHERE status='pending' ORDER BY id LIMIT 1")
        if not d:
            return "📝 Черновиков нет", [[("⬅️ Диалоги", "dialogs")], HOME]
        return f"📝 Черновик\n\nВопрос: {cut(d['question'], 1000)}\n\nОтвет: {d['text']}", [
            [("📤 Отправить", f"draft_send:{d['id']}"), ("🗑 Отклонить", f"draft_drop:{d['id']}")],
            [("👍 Хороший пример", f"rate:{d['id']}-1"), ("👎 Плохой пример", f"rate:{d['id']}-0")],
            [("⬅️ Диалоги", "dialogs")], HOME,
        ]

    async def draft_send(self, arg):
        d = self.db.one("SELECT * FROM drafts WHERE id=?", int(arg))
        # Атомарный захват: двойное нажатие не отправит ответ дважды.
        claimed = self.db.run("UPDATE drafts SET status='sent' WHERE id=? AND status='pending'", int(arg))
        note = "Уже обработан"
        if claimed.rowcount:
            try:
                await self.app.assistant.send(d["chat_id"], d["text"], "owner")
                note = "Отправлено"
            except Exception as error:
                self.db.run("UPDATE drafts SET status='pending' WHERE id=?", int(arg))
                note = f"Не отправлено: {type(error).__name__}"
        text, buttons = await self.drafts()
        return f"{note}\n\n{text}", buttons

    async def draft_drop(self, arg):
        self.db.run("UPDATE drafts SET status='dropped' WHERE id=? AND status='pending'", int(arg))
        return await self.drafts()

    async def rate(self, arg):
        draft_id, _, good = arg.partition("-")
        d = self.db.one("SELECT * FROM drafts WHERE id=?", int(draft_id))
        if d:
            self.db.run("INSERT INTO ratings(question,answer,good,ts) VALUES(?,?,?,?)",
                        cut(d["question"], 500), d["text"], int(good), time.time())
        text, buttons = await self.drafts()
        return f"Пример сохранён\n\n{text}", buttons

    async def ai(self, _=""):
        return "🤖 Автоответы и ИИ", [
            [self.switch("auto_replies", "Автоответы")],
            [self.switch("reply_presale", "Отвечать до покупки")],
            [self.switch("reply_orders", "Отвечать по заказам")],
            [self.switch("draft_only", "Только подготовка ответа")],
            [(f"Тон: {TONE[self.db.get('tone')]}", "cycle:tone")],
            [(f"Длина: {LENGTH[self.db.get('length')]}", "cycle:length")],
            [(f"Продажная активность: {SALES[self.db.get('sales')]}", "cycle:sales")],
            [("📚 База знаний", "kb"), ("🧪 Тест ответа", "input:test_ai")],
            [("🙋 Переданные диалоги", "dialogs:handed"), ("⭐ Примеры", "ratings")], HOME,
        ]

    async def cycle(self, key):
        options = list(CHOICES[key])
        self.db.set(key, options[(options.index(self.db.get(key)) + 1) % len(options)])
        return await self.ai()

    async def kb(self, _=""):
        rows = self.db.all("SELECT * FROM kb ORDER BY id DESC LIMIT 20")
        text = "📚 База знаний. ИИ отвечает только по этим фактам и данным лота.\n\n" + (
            "\n".join(f"#{r['id']} [{KB_TOPICS[r['topic']]}{', лот ' + r['lot_id'] if r['lot_id'] else ''}] "
                      f"{cut(r['text'], 150)}" for r in rows) or "Пока пусто.")
        delete = [(f"🗑 #{r['id']}", f"kb_del:{r['id']}") for r in rows]
        return text, [delete[i:i + 4] for i in range(0, len(delete), 4)] + [
            [("➕ Добавить факт", "kb_topics")], [("⬅️ ИИ", "ai")], HOME]

    async def kb_topics(self, _=""):
        items = [(name, f"input:kb_add:{key}") for key, name in KB_TOPICS.items()]
        return "Выберите тему факта", [items[i:i + 2] for i in range(0, len(items), 2)] + [[("⬅️ База", "kb")]]

    async def kb_del(self, arg):
        self.db.run("DELETE FROM kb WHERE id=?", int(arg))
        return await self.kb()

    async def ratings(self, _=""):
        rows = self.db.all("SELECT * FROM ratings ORDER BY id DESC LIMIT 10")
        body = "\n\n".join(f"{'👍' if r['good'] else '👎'} {cut(r['question'], 100)}\n→ {cut(r['answer'], 150)}" for r in rows)
        return "⭐ Примеры ответов\n\n" + (body or "Отмечайте ответы в черновиках."), [[("⬅️ ИИ", "ai")], HOME]

    async def services(self, _=""):
        try:
            alive = "доступен" if await self.app.provider.ping() else "недоступен"
        except Exception:
            alive = "недоступен"
        lots = self.db.all("SELECT * FROM lots ORDER BY service_id IS NULL, title")
        bound = [f"{cut(l['title'], 60)}: услуга {l['service_id']}, {l['quantity']} шт." for l in lots if l["service_id"]]
        body = "\n".join(bound[:30]) or ("Ни один лот не привязан." if lots else "Сначала добавьте лоты.")
        if len(lots) > 15:
            body += "\n\nОстальные лоты привязываются на экране самого лота."
        return f"🔌 Поставщик: {self.app.provider.name}, {alive}\n\n{body}", [
            [(f"Привязать: {l['title']}", f"input:lot_service:{l['id']}")] for l in lots[:15]
        ] + [[("📈 Лоты", "lots")], HOME]

    async def lots(self, arg=""):
        offset = int(arg or 0)
        total = self.db.one("SELECT COUNT(*) FROM lots")[0]
        rows = self.db.all("SELECT * FROM lots ORDER BY title, id LIMIT ? OFFSET ?", PAGE, offset)
        buttons = [[(f"{mark(l['raise_enabled'])} {l['title']}", f"lot:{l['id']}")] for l in rows]
        nav = []
        if offset:
            nav.append(("⬅️", f"lots:{max(0, offset - PAGE)}"))
        if offset + PAGE < total:
            nav.append(("➡️", f"lots:{offset + PAGE}"))
        sync = self.app.lot_sync
        profile = f"https://funpay.com/users/{sync.user_id}/" if sync.user_id else "не указан"
        text = f"📈 Лоты: {total}\n\nПрофиль FunPay: {profile}\nКопирование: {sync.state()}"
        return text, buttons + ([nav] if nav else []) + [
            [("📥 Скопировать с FunPay", "lot_copy")],
            [self.switch("lot_sync", "Копировать автоматически")],
            [("🔗 Мой профиль", "input:profile"), ("➕ Добавить вручную", "input:lot_add")], HOME]

    async def lot_copy(self, _=""):
        await self.app.lot_sync.sync()
        if not self.app.lot_sync.user_id:
            return await self.input("profile")
        return await self.lots()

    async def in_profile(self, text, _):
        self.app.lot_sync.set_profile(text)
        return await self.lot_copy()

    async def lot(self, arg):
        l = self.db.one("SELECT * FROM lots WHERE id=?", arg)
        if not l:
            return "Лот не найден", [[("⬅️ Лоты", "lots")]]
        when = lambda ts: time.strftime("%d.%m %H:%M", time.localtime(ts)) if ts else "—"
        text = (
            f"{l['title']} (ID {l['id']})\nАвтонакрутка: "
            + (f"услуга {l['service_id']}, {l['quantity']} за 1 шт." if l["service_id"] else "выключена")
            + f"\nЦена: {l['price'] if l['price'] is not None else '—'}\n{l['description']}\n\n"
            f"Автоподнятие: {'вкл' if l['raise_enabled'] else 'выкл'}\nИнтервал: {l['interval_min'] or 'не задан'} мин\n"
            f"Последнее поднятие: {when(l['last_raise'])}\nСледующее: {when(l['next_raise'])}\n"
            f"Результат: {l['last_result'] or '—'}"
        )
        return text, [
            [(f"{mark(l['raise_enabled'])} Автоподнятие", f"lot_toggle:{arg}"), ("⏱ Интервал", f"input:lot_interval:{arg}")],
            [("⬆️ Поднять сейчас", f"lot_raise:{arg}"), ("🚀 Автонакрутка", f"input:lot_service:{arg}")],
            [("🗑 Удалить", f"lot_ask_del:{arg}"), ("⬅️ Лоты", "lots")], HOME,
        ]

    async def lot_toggle(self, arg):
        l = self.db.one("SELECT * FROM lots WHERE id=?", arg)
        if l and not l["raise_enabled"] and not l["interval_min"]:
            text, buttons = await self.lot(arg)
            return f"Сначала задайте интервал.\n\n{text}", buttons
        self.db.run("UPDATE lots SET raise_enabled=1-raise_enabled WHERE id=?", arg)
        return await self.lot(arg)

    async def lot_raise(self, arg):
        l = self.db.one("SELECT * FROM lots WHERE id=?", arg)
        if l and l["last_result"] and l["next_raise"] and l["next_raise"] > time.time():
            note = "Ещё не прошёл интервал или cooldown"
        else:
            note = await self.app.lots.raise_lot(arg)
        text, buttons = await self.lot(arg)
        return f"{note}\n\n{text}", buttons

    async def lot_ask_del(self, arg):
        return "Удалить лот из панели?", [[("Да, удалить", f"lot_del:{arg}"), ("Отмена", f"lot:{arg}")]]

    async def lot_del(self, arg):
        self.db.run("DELETE FROM lots WHERE id=?", arg)
        return await self.lots()

    async def stats(self, arg=""):
        days = int(arg or 0)
        since = time.time() - days * 86400 if days else 0
        row = self.db.one(
            "SELECT COUNT(*) total, COALESCE(SUM(status='completed'),0) done,"
            " SUM(CASE WHEN status='completed' THEN price END) turnover, SUM(cost) expenses,"
            " SUM(CASE WHEN status='completed' THEN price - cost END) profit,"
            " COALESCE(SUM(status='completed' AND price IS NOT NULL AND cost IS NOT NULL),0) full_count"
            " FROM orders WHERE created>=?", since)
        money = lambda v: f"{v:.2f} ₽" if v is not None else "нет данных"
        return (
            f"📊 Статистика {'за %d дн.' % days if days else 'за всё время'}\n\n"
            f"Заказов: {row['total']}, выполнено: {row['done']}\n"
            f"Оборот (выполненные с известной ценой): {money(row['turnover'])}\n"
            f"Расходы (известная стоимость поставщика): {money(row['expenses'])}\n"
            f"Прибыль (по {row['full_count']} заказам с ценой и стоимостью): {money(row['profit'])}"
        ), [[("Сутки", "stats:1"), ("Неделя", "stats:7"), ("Всё время", "stats")], HOME]

    async def notify(self, _=""):
        return "🔔 Уведомления", [[self.switch(k, name)] for k, name in NOTIFICATIONS.items()] + [HOME]

    async def logs(self, _=""):
        rows = self.db.all("SELECT * FROM logs ORDER BY id DESC LIMIT 20")
        body = "\n".join(f"{time.strftime('%d.%m %H:%M', time.localtime(r['ts']))} {r['level']} "
                         f"{r['source']}: {cut(r['text'], 120)}" for r in rows)
        return "🧾 Журнал\n\n" + (body or "Пусто"), [[("🔄 Обновить", "logs"), ("🧹 Очистить", "logs_clear")], HOME]

    async def logs_clear(self, _=""):
        self.db.run("DELETE FROM logs")
        return await self.logs()

    async def settings(self, _=""):
        rows = [
            [("▶️ Снять остановку" if self.db.flag("emergency_stop") else "🛑 АВАРИЙНАЯ ОСТАНОВКА", "t:emergency_stop")],
            [self.switch("mod_orders", "Обработка заказов")],
            [self.switch("mod_messages", "Сообщения покупателям")],
            [self.switch("mod_lots", "Поднятие лотов")],
            [("🔑 Аккаунт FunPay", "golden")],
            [("🩺 Диагностика", "diagnostics")],
        ]
        if self.app.funpay.is_mock:
            rows.append([("🧪 Сообщение покупателя", "input:sim_message"), ("🧪 Заказ", "input:sim_order")])
            rows.append([("🧪 Завершить тестовые заказы", "sim_complete")])
        return "⚙️ Настройки", rows + [HOME]

    async def golden(self, _=""):
        account = self.app.account
        text = (
            f"🔑 Аккаунт FunPay: {account.state}\n\n"
            "С ключом бот читает и пишет в чаты и берёт новые заказы. Поднятие лотов пока не работает.\n\n"
            "Ответы ИИ уходят черновиками вам, пока включено «ИИ → Только подготовка ответа»."
        )
        rows = [[("✍️ Заменить golden_key" if account.saved else "✍️ Вставить golden_key", "input:golden_key")]]
        if account.saved:
            rows.append([("🔄 Проверить вход", "golden_check"), ("🗑 Удалить ключ", "golden_ask_del")])
        return text, rows + [[("⬅️ Настройки", "settings")], HOME]

    async def golden_check(self, _=""):
        await self.app.account.verify()
        return await self.golden()

    async def golden_ask_del(self, _=""):
        return "Удалить сохранённый golden_key?", [[("Да, удалить", "golden_del"), ("Отмена", "golden")]]

    async def golden_del(self, _=""):
        self.app.account.forget()
        return await self.golden()

    async def diagnostics(self, _=""):
        async def check(client):
            try:
                return "отвечает" if await client.ping() else "не отвечает"
            except Exception as error:
                return type(error).__name__
        text = (
            f"🩺 Диагностика\nFunPay ({self.app.funpay.name}): {await check(self.app.funpay)}\n"
            f"Поставщик ({self.app.provider.name}): {await check(self.app.provider)}\n"
            f"ИИ: {self.app.llm.model}, {'ключ задан' if self.app.llm.configured else 'ключа нет'}\n"
            f"Фоновых задач: {sum(not t.done() for t in self.scheduler.tasks)}"
        )
        return text, [[("⬅️ Настройки", "settings")], HOME]

    async def sim_complete(self, _=""):
        if self.app.provider.is_mock:
            for o in self.db.all("SELECT provider_id FROM orders WHERE status='in_progress'"):
                self.app.provider.complete(o["provider_id"])
            await self.app.orders.check_statuses()
        return await self.orders()

    async def toggle(self, key):
        if key not in TOGGLES:
            return await self.home()
        self.db.toggle(key)
        if key in NOTIFICATIONS:
            return await self.notify()
        if key == "lot_sync":
            return await self.lots()
        if key.startswith("mod_") or key == "emergency_stop":
            return await self.settings()
        return await self.ai()

    async def input(self, arg):
        kind, _, extra = arg.partition(":")
        self.pending = (kind, extra)
        return PROMPTS[kind], [[("✖️ Отмена", "home")]]

    ROUTES = (
        "home orders order ask_retry retry reconcile close dialogs dialog take release drafts draft_send "
        "draft_drop rate ai cycle kb kb_topics kb_del ratings services lots lot lot_copy lot_toggle lot_raise "
        "lot_ask_del lot_del stats notify logs logs_clear settings golden golden_check golden_ask_del golden_del "
        "diagnostics sim_complete input"
    ).split()

    async def screen(self, data: str):
        name, _, arg = data.partition(":")
        if name == "t":
            return await self.toggle(arg)
        if name not in self.ROUTES:
            return await self.home()
        return await getattr(self, name)(arg)

    # ---------- ввод текста ----------

    async def text_input(self, text: str):
        if not self.pending or text.startswith("/"):
            self.pending = None
            return await self.home()
        kind, extra = self.pending
        self.pending = None
        try:
            result = await getattr(self, f"in_{kind}")(text.strip(), extra)
        except ValueError as error:
            self.pending = (kind, extra)
            return f"Не получилось: {error}\n\n{PROMPTS[kind]}", [[("✖️ Отмена", "home")]]
        return result

    def is_secret(self, text: str) -> bool:
        """Такое сообщение нужно удалить из чата, даже если бот перезапускался и не ждал ключ."""
        return bool(self.pending and self.pending[0] == "golden_key") or looks_like_key(text.strip())

    async def in_golden_key(self, text, _):
        await self.app.account.save(text)
        return await self.golden()

    async def in_test_ai(self, text, _):
        lot_id, question = split_lot(text)
        answer, reason = await self.app.assistant.generate(question, lot_id, None)
        result = f"Ответ ИИ:\n{answer}" if answer else f"Передал бы вам. Причина: {reason}"
        return f"🧪 {result}\n\nПокупателю ничего не отправлено.", [[("🧪 Ещё вопрос", "input:test_ai"), ("⬅️ ИИ", "ai")]]

    async def in_kb_add(self, text, topic):
        lot_id, fact = split_lot(text)
        if topic not in KB_TOPICS or not fact or len(fact) > 600:
            raise ValueError("нужен текст до 600 символов")
        self.db.run("INSERT INTO kb(lot_id,topic,text) VALUES(?,?,?)", lot_id or None, topic, fact)
        return await self.kb()

    async def in_reply(self, text, dialog_id):
        d = self.db.one("SELECT * FROM dialogs WHERE id=?", int(dialog_id))
        if not d:
            return await self.dialogs()
        try:
            await self.app.assistant.send(d["chat_id"], text, "owner")
        except Exception as error:
            raise ValueError(f"сообщение не отправлено ({type(error).__name__})") from error
        return await self.dialog(dialog_id)

    async def in_lot_add(self, text, _):
        parts = [p.strip() for p in text.split("|", 3)]
        if len(parts) < 3 or not parts[0] or not parts[1]:
            raise ValueError("нужны ID, название и цена через |")
        lot_id, title = parts[0], parts[1]
        if not lot_id.isascii() or not lot_id.replace("-", "").isalnum() or len(lot_id) > 30:
            raise ValueError("ID — латиница и цифры, до 30 символов")
        price = float(parts[2].replace(",", "."))
        if not 0 <= price < 10**9:
            raise ValueError("некорректная цена")
        self.db.run(
            "INSERT INTO lots(id,title,price,description) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
            "title=excluded.title, price=excluded.price, description=excluded.description",
            lot_id, title[:100], price, (parts[3] if len(parts) > 3 else "")[:1000])
        return await self.lot(lot_id)

    async def in_lot_interval(self, text, lot_id):
        minutes = int(text)
        if not 0 <= minutes <= 10080:
            raise ValueError("от 0 до 10080")
        self.db.run(
            "UPDATE lots SET interval_min=?, raise_enabled=CASE WHEN ?=0 THEN 0 ELSE raise_enabled END WHERE id=?",
            minutes or None, minutes, lot_id)
        return await self.lot(lot_id)

    async def in_lot_service(self, text, lot_id):
        services = getattr(self.app.provider, "services", None)
        words = text.split()
        if text == "-":
            service, quantity = None, None
        elif len(words) == 2 and words[0].isdigit() and words[1].isdigit():
            service, quantity = words[0], int(words[1])
            if quantity <= 0:
                raise ValueError("количество должно быть больше нуля")
            if services:
                info = (await self.provider_services()).get(service)
                if not info:
                    raise ValueError("такой услуги нет на панели")
                if not int(info["min"]) <= quantity <= int(info["max"]):
                    raise ValueError(f"для этой услуги количество от {info['min']} до {info['max']}")
        elif services:
            found = [s for s in (await self.provider_services()).values()
                     if all(w.lower() in f"{s['name']} {s.get('category', '')}".lower() for w in words)]
            found.sort(key=lambda s: float(s["rate"]))
            body = "\n\n".join(f"{s['service']}: {cut(s['name'], 150)}\n{s['rate']} за 1000, от {s['min']} до {s['max']}"
                                for s in found[:15]) or "Ничего не нашлось."
            self.pending = ("lot_service", lot_id)
            return (f"Найдено: {len(found)}, самые дешёвые:\n\n{body}\n\n{PROMPTS['lot_service']}",
                    [[("✖️ Отмена", f"lot:{lot_id}")]])
        else:
            raise ValueError("нужны ID услуги и количество числами")
        self.db.run("UPDATE lots SET service_id=?, quantity=? WHERE id=?", service, quantity, lot_id)
        return await self.lot(lot_id)

    async def provider_services(self) -> dict:
        try:
            return await self.app.provider.services()
        except Exception as error:
            raise ValueError(f"панель накрутки недоступна ({type(error).__name__}: {error})") from error

    async def in_sim_message(self, text, _):
        lot_id, message = split_lot(text)
        self.app.funpay.push("message", text=message, lot_id=lot_id)
        await self.scheduler.poll_once()
        await self.scheduler.drain()
        return await self.dialogs()

    async def in_sim_order(self, text, _):
        lot_id, link, quantity, price = text.split()
        self.app.funpay.push(
            "order_paid", lot_id=lot_id, order_id=f"TEST-{uuid.uuid4().hex[:6]}",
            params={"link": link, "quantity": quantity}, price=float(price.replace(",", ".")))
        await self.scheduler.poll_once()
        await self.scheduler.drain()
        return await self.orders()


class OwnerOnly(BaseMiddleware):
    """Проверка ID на сервере для каждого обновления."""

    def __init__(self, owner_id: int):
        self.owner_id = owner_id

    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        chat = data.get("event_chat")
        if not user or user.id != self.owner_id or (chat and chat.type != "private"):
            return None
        return await handler(event, data)


def build_dispatcher(app, scheduler) -> Dispatcher:
    panel = Panel(app, scheduler)
    dispatcher = Dispatcher()
    dispatcher.update.outer_middleware(OwnerOnly(app.config.owner_id))

    @dispatcher.message()
    async def on_text(message: Message):
        if message.text is None:
            return
        raw, warning = message.text, ""
        if not raw.startswith("/") and panel.is_secret(raw):
            # Сначала убираем ключ из переписки, потом обрабатываем.
            try:
                await message.delete()
            except Exception:
                warning = "⚠️ Не удалось удалить сообщение с ключом. Удалите его вручную.\n\n"
            if not panel.pending or panel.pending[0] != "golden_key":
                panel.pending = None
                await message.answer(
                    warning + "Это похоже на golden_key, поэтому сообщение не обрабатывалось.",
                    reply_markup=keyboard([[("🔑 Аккаунт FunPay", "golden")], HOME]))
                return
        text, rows = await panel.text_input(raw)
        await message.answer(warning + cut(text, 4000), reply_markup=keyboard(rows))

    @dispatcher.callback_query()
    async def on_button(query: CallbackQuery):
        await query.answer()
        if not (query.data or "").startswith("input:"):
            panel.pending = None
        text, rows = await panel.screen(query.data or "home")
        try:
            await query.message.edit_text(cut(text, 4000), reply_markup=keyboard(rows))
        except TelegramBadRequest as error:
            if "not modified" not in str(error):
                await query.message.answer(cut(text, 4000), reply_markup=keyboard(rows))

    return dispatcher

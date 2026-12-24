"""Чаты и заказы настоящего FunPay по golden_key владельца.

Официального API у FunPay нет. Адреса и формат запросов взяты из открытой библиотеки
FunPayAPI проекта FunPay Cardinal (github.com/sidor0912/FunPayCardinal).
"""

import asyncio
import json
import logging
import re
import time
import unicodedata

import aiohttp
from bs4 import BeautifulSoup

from database.db import Database

from .base import Event, RaiseResult

BASE = "https://funpay.com/"
# Невидимый символ в начале сообщений бота, как в FunPay Cardinal.
BOT_MARK = "\u2061"
ORDERS_EVERY = 30
log = logging.getLogger("funpay")


class FunPayError(Exception):
    pass


def clean(text: str) -> str:
    """Без пробелов и невидимых символов по краям."""
    return "".join(c for c in text if unicodedata.category(c) != "Cf").strip()


def parse_bookmarks(page: str) -> list[dict]:
    chats = []
    for item in BeautifulSoup(page, "html.parser").select("a.contact-item"):
        node, last = item.get("data-name"), item.get("data-node-msg")
        name = item.select_one(".media-user-name")
        if node and last:
            chats.append({"node": node, "last": int(last), "buyer": name.get_text(strip=True) if name else "покупатель"})
    return chats


def message_text(fragment: str) -> str:
    body = BeautifulSoup(fragment.replace("<br />", "\n").replace("<br>", "\n"), "html.parser")
    text = body.select_one(".chat-msg-text")
    if text:
        return clean(text.get_text())
    return "[изображение]" if body.select_one(".chat-img-link") else ""


def parse_sales(page: str) -> list[dict]:
    """Оплаченные заказы со страницы «Мои продажи»."""
    soup = BeautifulSoup(page, "html.parser")
    if not soup.select_one(".user-link-name"):
        raise FunPayError("FunPay не принял golden_key")
    orders = []
    for item in soup.select("a.tc-item.info"):
        number = item.select_one(".tc-order")
        description = item.select_one(".order-desc div")
        if not number or not description:
            raise FunPayError("неизвестная разметка страницы продаж")
        orders.append({"id": number.get_text(strip=True).lstrip("#"), "description": description.get_text(strip=True)})
    return orders


def match_lot(description: str, lots) -> str:
    """ID лота по описанию заказа. Пусто, если подходящего нет или их несколько."""
    norm = lambda s: " ".join(s.split()).lower()
    text = norm(description)
    found = [(len(t), lot["id"]) for lot in lots if (t := norm(lot["title"])) and (text == t or text.startswith(t + ","))]
    if not found:
        return ""
    longest = max(size for size, _ in found)
    best = [lot_id for size, lot_id in found if size == longest]
    return best[0] if len(best) == 1 else ""


class LiveFunPay:
    is_mock = False

    def __init__(self, db: Database, account):
        self.db, self.account = db, account
        self._key = self._csrf = self._phpsessid = ""
        self._user_id = 0
        self._orders_at = 0.0
        self.error: str | None = None  # None — ещё не подключались
        self._http: aiohttp.ClientSession | None = None
        self._login_lock = asyncio.Lock()

    @property
    def name(self) -> str:
        if not self.account.saved:
            return "не подключены (нужен golden_key)"
        return f"ошибка — {self.error}" if self.error else "настоящий сайт"

    # ---------- запросы ----------

    async def _request(self, method: str, path: str, **kwargs) -> str:
        if self._http is None:
            self._http = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=20), cookie_jar=aiohttp.DummyCookieJar())
        url, where = BASE + path, path.split("?")[0] or "главная"
        for _ in range(3):
            cookies = f"golden_key={self._key}" + (f"; PHPSESSID={self._phpsessid}" if self._phpsessid else "")
            headers = {"User-Agent": "Mozilla/5.0", "Cookie": cookies, **kwargs.get("headers", {})}
            async with self._http.request(
                    method, url, data=kwargs.get("data"), headers=headers, allow_redirects=False) as response:
                if "PHPSESSID" in response.cookies:
                    self._phpsessid = response.cookies["PHPSESSID"].value
                if response.status == 403 or response.headers.get("Location", "").endswith("account/login"):
                    self._csrf = ""
                    raise FunPayError(f"{where}: FunPay не принял golden_key (HTTP {response.status})")
                if response.status in (301, 302) and method == "GET":
                    url = response.headers.get("Location", "")
                    # Ключ отправляется только на funpay.com; переход на вход означает отказ.
                    if url.startswith(BASE):
                        continue
                if response.status != 200:
                    self._csrf = ""  # в следующий раз войдём заново
                    raise FunPayError(f"{where}: HTTP {response.status}")
                return await response.text()
        raise FunPayError(f"{where}: слишком много перенаправлений")

    async def _api(self, path: str, **kwargs):
        answer = json.loads(await self._request(kwargs.pop("method", "GET"), path, **kwargs))
        if answer.get("status") != "SUCCESS":
            self._csrf = ""
            raise FunPayError(f"{path}: FunPay отклонил запрос")
        return answer["data"]

    async def _login(self) -> None:
        async with self._login_lock:
            key = self.account.key()
            if not key:
                raise FunPayError("golden_key не задан")
            if key == self._key and self._csrf:
                return
            self._key, self._phpsessid = key, ""
            # Та же главная страница, что и при проверке входа: api/account/get отвечал 403.
            page = await self._request("GET", "")
            found = BeautifulSoup(page, "html.parser").find("body", attrs={"data-app-data": True})
            if not found:
                raise FunPayError("главная: неизвестная разметка")
            data = json.loads(found["data-app-data"])
            if not int(data["userId"]):
                raise FunPayError("FunPay не принял golden_key: вход не выполнен")
            self._user_id, self._csrf = int(data["userId"]), data["csrf-token"]

    async def _runner(self, objects: list, request=None) -> dict:
        form = {"objects": json.dumps(objects), "request": json.dumps(request) if request else "False",
                "csrf_token": self._csrf}
        return json.loads(await self._request("POST", "runner/", data=form, headers={
            "X-Requested-With": "XMLHttpRequest", "Accept": "*/*"}))

    async def _order(self, order_id: str) -> dict:
        data = await self._api("api/orders/get", method="POST", headers={
            "Content-Type": "application/json", "Accept-Language": "ru"},
            data=json.dumps({"order_uids": [order_id], "include": ["details", "users"]}))
        return data[order_id]

    # ---------- события ----------

    async def poll(self) -> list[Event]:
        if not self.account.saved:
            return []
        try:
            events = await self._poll()
        except Exception as error:
            # Свои сообщения FunPayError не содержат секретов, у чужих берём только тип.
            self._report(str(error) if isinstance(error, FunPayError) else type(error).__name__)
            raise
        self._report("")
        return events

    def _report(self, error: str) -> None:
        if error == self.error:
            return
        self.error = error
        if error:
            log.warning("FunPay: %s", error)
            self.db.log("error", "funpay", error)
        else:
            log.info("FunPay: чаты читаются")

    async def _poll(self) -> list[Event]:
        await self._login()
        answer = await self._runner([{"type": "chat_bookmarks", "id": self._user_id, "tag": "", "data": False}])
        chats = next((parse_bookmarks(o["data"]["html"]) for o in answer["objects"]
                      if o.get("type") == "chat_bookmarks" and o.get("data")), [])
        if self.db.get("fp_account") != str(self._user_id):
            await self._start(chats)
            self._orders_at = 0.0  # прежние заказы отметить сразу
        events = await self._messages(chats)
        if events:
            log.info("новых сообщений: %d", len(events))
        if time.time() - self._orders_at >= ORDERS_EVERY:
            self._orders_at = time.time()
            try:
                events += await self._orders()
            except Exception as error:
                detail = str(error) if isinstance(error, FunPayError) else type(error).__name__
                log.warning("заказы: %s", detail)
                self.db.log("error", "funpay", f"заказы: {detail}")
        return events

    async def _start(self, chats: list[dict]) -> None:
        """Первое подключение: всё, что уже есть, не обрабатываем (без ответов и накрутки задним числом)."""
        self.db.run("DELETE FROM settings WHERE key='fp_orders'")
        self.db.run("DELETE FROM settings WHERE key LIKE 'fp_seen:%'")
        self.db.set("fp_baseline", str(max((c["last"] for c in chats), default=0)))
        self.db.set("fp_account", str(self._user_id))
        self.db.log("info", "funpay", "чаты подключены")
        log.info("чаты подключены, старые сообщения пропущены")

    async def _messages(self, chats: list[dict]) -> list[Event]:
        events = []
        baseline = int(self.db.get("fp_baseline") or 0)
        for chat in chats:
            seen = int(self.db.get(f"fp_seen:{chat['node']}") or baseline)
            if chat["last"] <= seen:
                continue
            try:
                history = json.loads(await self._request(
                    "GET", f"chat/history?node={chat['node']}&last_message=99999999999999999999",
                    headers={"X-Requested-With": "XMLHttpRequest"}))
                new = [m for m in history["chat"]["messages"] if int(m["id"]) > seen]
                texts, last = [], seen
                for message in new:
                    last = max(last, int(message["id"]))
                    if int(message["author"]) == self._user_id:
                        texts = []  # на прежние вопросы уже ответили
                    elif int(message["author"]) and (text := message_text(message["html"])):
                        texts.append(text)
                if texts:
                    events.append(Event(f"msg:{last}", "message", chat["node"], chat["buyer"],
                                        "\n".join(texts)[-2000:], await self._viewing(chat["node"])))
                self.db.set(f"fp_seen:{chat['node']}", str(max(last, chat["last"])))
            except Exception as error:
                log.warning("чат не прочитан: %s", type(error).__name__)
                self.db.log("error", "funpay", f"чат не прочитан: {type(error).__name__}")
        return events

    async def _viewing(self, node: str) -> str:
        """ID лота, который сейчас смотрит покупатель, чтобы ИИ отвечал по его описанию."""
        try:
            buyer = next(i for i in node.split("-")[1:] if i != str(self._user_id))
            answer = await self._runner([{"type": "c-p-u", "id": buyer, "tag": "", "data": False}])
            data = next(o["data"] for o in answer["objects"] if o.get("type") == "c-p-u")
            found = re.search(r"lots/offer\?id=(\d+)", data["html"]["desktop"])
            return found.group(1) if found else ""
        except Exception:
            return ""

    async def _orders(self) -> list[Event]:
        events = []
        lots = self.db.all("SELECT id,title FROM lots")
        sales = parse_sales(await self._request("GET", "orders/trade?state=paid"))
        if self.db.get("fp_orders") != "1":  # первое чтение: прежние заказы не накручиваем
            for sale in sales:
                self.db.claim_event(f"order:{sale['id']}")
            self.db.set("fp_orders", "1")
            return []
        for sale in sales:
            event_id = f"order:{sale['id']}"
            if self.db.one("SELECT 1 FROM events WHERE id=?", event_id):
                continue
            try:
                order = await self._order(sale["id"])
            except Exception as error:  # один непрочитанный заказ не должен задерживать остальные
                self.db.log("error", "funpay", f"заказ {sale['id']}: {type(error).__name__}")
                continue
            details = order.get("type_data") or {}
            fields = " ".join(str(f.get("value", "")) for f in (details.get("fields") or {}).values())
            events.append(Event(
                event_id, "order_paid", order["chat"]["node_name"], order["buyer"].get("name") or "покупатель",
                lot_id=match_lot(sale["description"], lots), order_id=sale["id"],
                params={"link": fields, "amount": details.get("amount") or 1},
                price=float(order["amount"]) if order.get("currency", "").lower() in ("rub", "₽") else None))
        return events

    # ---------- действия ----------

    async def is_paid(self, order_id: str) -> bool:
        """Заказ всё ещё оплачен (не возвращён и не закрыт)."""
        await self._login()
        return (await self._order(order_id))["status"] == "paid"

    async def send_message(self, chat_id: str, text: str) -> None:
        await self._login()
        answer = await self._runner(
            [{"type": "chat_node", "id": chat_id, "tag": "", "data": {"node": chat_id, "last_message": 0, "content": ""}}],
            {"action": "chat_message", "data": {"node": chat_id, "last_message": 0, "content": BOT_MARK + text}})
        response = answer.get("response")
        if not response or response.get("error"):
            raise FunPayError("сообщение не доставлено")

    async def raise_lot(self, lot_id: str) -> RaiseResult:
        return RaiseResult(False, 86400, "поднятие на настоящем FunPay пока не сделано")

    async def ping(self) -> bool:
        await self._login()
        return True

    async def close(self) -> None:
        if self._http:
            await self._http.close()

"""Тестовый FunPay в памяти. К настоящему сайту не обращается."""

import uuid

from .base import Event, RaiseResult


class MockFunPay:
    name = "тестовый режим (настоящий FunPay не подключён)"
    is_mock = True

    def __init__(self):
        self.queue: list[Event] = []
        self.sent: list[tuple[str, str]] = []
        self.raised: list[str] = []
        self.online = True
        self.cooldown_sec = 0

    def push(self, kind: str, chat_id: str = "test-chat", buyer: str = "Тестовый покупатель", **kw) -> Event:
        event = Event(id=kw.pop("id", None) or uuid.uuid4().hex, kind=kind, chat_id=chat_id, buyer=buyer, **kw)
        self.queue.append(event)
        return event

    async def poll(self) -> list[Event]:
        if not self.online:
            raise ConnectionError("FunPay недоступен")
        events, self.queue = self.queue, []
        return events

    async def send_message(self, chat_id: str, text: str) -> None:
        if not self.online:
            raise ConnectionError("FunPay недоступен")
        self.sent.append((chat_id, text))

    async def raise_lot(self, lot_id: str) -> RaiseResult:
        if not self.online:
            raise ConnectionError("FunPay недоступен")
        if self.cooldown_sec:
            return RaiseResult(False, self.cooldown_sec, "рано поднимать")
        self.raised.append(lot_id)
        return RaiseResult(True)

    async def is_paid(self, order_id: str) -> bool:
        return True

    async def ping(self) -> bool:
        return self.online

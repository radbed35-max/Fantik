"""Граница с FunPay. Реальный клиент реализует тот же интерфейс."""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Event:
    id: str
    kind: str  # message | order_paid | review | order_confirmed
    chat_id: str
    buyer: str
    text: str = ""
    lot_id: str = ""
    order_id: str = ""
    params: dict = field(default_factory=dict)  # link, quantity
    price: float | None = None


@dataclass(frozen=True)
class RaiseResult:
    ok: bool
    cooldown_sec: int = 0
    error: str = ""


class FunPayClient(Protocol):
    name: str
    is_mock: bool

    async def poll(self) -> list[Event]: ...
    async def send_message(self, chat_id: str, text: str) -> None: ...
    async def is_paid(self, order_id: str) -> bool: ...
    async def raise_lot(self, lot_id: str) -> RaiseResult: ...
    async def ping(self) -> bool: ...

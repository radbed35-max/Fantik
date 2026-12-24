"""Граница с сайтом поставщика. Реальный адаптер появится после получения документации API."""

from dataclasses import dataclass
from typing import Protocol


class ProviderError(Exception):
    """Поставщик точно отклонил запрос: заказ не создан."""


@dataclass(frozen=True)
class ProviderStatus:
    state: str  # in_progress | completed | failed
    cost: float | None = None


class Provider(Protocol):
    name: str
    is_mock: bool

    async def create_order(self, service_id: str, link: str, quantity: int, client_ref: str) -> str:
        """ProviderError означает отказ. Любое другое исключение означает неизвестный исход."""
        ...

    async def status(self, provider_id: str) -> ProviderStatus: ...
    async def find_by_ref(self, client_ref: str) -> str | None: ...
    async def ping(self) -> bool: ...

"""Тестовый поставщик. Денег не тратит и никуда не обращается."""

from .base import ProviderStatus


class MockProvider:
    name = "тестовый режим (API поставщика не подключён)"
    is_mock = True

    def __init__(self):
        self.orders: dict[str, dict] = {}
        self.fail_with: Exception | None = None
        self.lose_response = False  # заказ создан, но ответ не дошёл

    async def create_order(self, service_id: str, link: str, quantity: int, client_ref: str) -> str:
        if self.fail_with:
            raise self.fail_with
        provider_id = f"mock-{len(self.orders) + 1}"
        self.orders[provider_id] = {"ref": client_ref, "state": "in_progress"}
        if self.lose_response:
            raise TimeoutError("ответ поставщика не получен")
        return provider_id

    async def status(self, provider_id: str) -> ProviderStatus:
        order = self.orders.get(provider_id)
        if not order:
            return ProviderStatus("in_progress")
        return ProviderStatus(order["state"])

    def complete(self, provider_id: str) -> None:
        if provider_id in self.orders:
            self.orders[provider_id]["state"] = "completed"

    async def find_by_ref(self, client_ref: str) -> str | None:
        return next((pid for pid, o in self.orders.items() if o["ref"] == client_ref), None)

    async def ping(self) -> bool:
        return True

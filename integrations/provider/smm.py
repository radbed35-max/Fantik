"""Панель накрутки со стандартным API v2: POST с key и action."""

import json
import time

import aiohttp

from .base import ProviderError, ProviderStatus


class SmmPanel:
    is_mock = False

    def __init__(self, url: str, key: str):
        self.url, self.key = url, key
        self._services: dict[str, dict] = {}
        self._services_at = 0.0

    @property
    def configured(self) -> bool:
        return bool(self.key and self.url.startswith("https://"))

    @property
    def name(self) -> str:
        return "панель накрутки" if self.configured else "не настроен (PROVIDER_API_URL и PROVIDER_API_KEY)"

    async def _call(self, action: str, **params):
        if not self.configured:
            raise ProviderError("не заданы PROVIDER_API_URL и PROVIDER_API_KEY")
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
            data = {"key": self.key, "action": action, **params}
            async with session.post(self.url, data=data, allow_redirects=False) as response:
                if response.status >= 500 or 300 <= response.status < 400:
                    raise ConnectionError(f"HTTP {response.status}")
                answer = json.loads(await response.text())
        if isinstance(answer, dict) and answer.get("error"):
            raise ProviderError(str(answer["error"])[:200].replace(self.key, "***"))
        return answer

    async def create_order(self, service_id: str, link: str, quantity: int, client_ref: str) -> str:
        answer = await self._call("add", service=service_id, link=link, quantity=quantity)
        return str(answer["order"])  # нет номера в ответе: исход неизвестен

    async def status(self, provider_id: str) -> ProviderStatus:
        answer = await self._call("status", order=provider_id)
        state = str(answer["status"]).lower()
        charge = answer.get("charge")
        cost = float(charge) if charge is not None and answer.get("currency", "RUB") == "RUB" else None
        if state == "completed":
            return ProviderStatus("completed", cost)
        if state in ("canceled", "cancelled", "partial", "fail", "error"):
            return ProviderStatus("failed", cost)
        return ProviderStatus("in_progress")

    async def find_by_ref(self, client_ref: str) -> str | None:
        raise ProviderError("панель не ищет заказы по номеру FunPay, проверьте на её сайте")

    async def services(self) -> dict[str, dict]:
        if time.time() - self._services_at > 600:
            self._services = {str(s["service"]): s for s in await self._call("services")}
            self._services_at = time.time()
        return self._services

    async def ping(self) -> bool:
        await self._call("balance")
        return True

    async def balance(self) -> str:
        answer = await self._call("balance")
        return f"{answer['balance']} {answer.get('currency', '')}".strip()

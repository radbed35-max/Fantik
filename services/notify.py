import logging
from typing import Awaitable, Callable

from database.db import Database

log = logging.getLogger("notify")


class Notifier:
    def __init__(self, db: Database, send: Callable[[str], Awaitable[None]]):
        self.db, self._send = db, send

    async def __call__(self, kind: str, text: str) -> None:
        if not self.db.flag(f"n_{kind}"):
            return
        try:
            await self._send(text[:3500])
        except Exception as error:  # сбой Telegram не должен ломать заказ
            log.warning("уведомление не отправлено: %s", type(error).__name__)

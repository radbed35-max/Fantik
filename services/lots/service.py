"""Поднятие лотов по расписанию. Интервал задаёт только владелец."""

import time

from database.db import Database
from integrations.funpay.base import FunPayClient
from services.notify import Notifier

RETRY_AFTER_ERROR = 600


class Lots:
    def __init__(self, db: Database, funpay: FunPayClient, notify: Notifier):
        self.db, self.funpay, self.notify = db, funpay, notify

    async def raise_lot(self, lot_id: str) -> str:
        if not self.db.active("mod_lots"):
            return "Поднятие выключено"
        lot = self.db.one("SELECT * FROM lots WHERE id=?", lot_id)
        if not lot:
            return "Лот не найден"
        now = time.time()
        interval = (lot["interval_min"] or 0) * 60
        try:
            result = await self.funpay.raise_lot(lot_id)
        except Exception as error:
            text, ok, wait = f"ошибка: {type(error).__name__}", False, max(RETRY_AFTER_ERROR, interval)
        else:
            ok = result.ok
            text = "поднят" if ok else result.error
            # cooldown площадки всегда важнее расписания
            wait = max(interval, result.cooldown_sec) if ok else (result.cooldown_sec or max(RETRY_AFTER_ERROR, interval))
        self.db.run(
            "UPDATE lots SET last_raise=CASE WHEN ? THEN ? ELSE last_raise END, next_raise=?, last_result=? WHERE id=?",
            ok, now, now + wait if wait else None, text, lot_id,
        )
        self.db.log("info" if ok else "error", "lots", f"{lot['title']}: {text}")
        await self.notify("raise", f"{'⬆️' if ok else '⚠️'} {lot['title']}: {text}")
        return text

    async def run_due(self) -> None:
        if not self.db.active("mod_lots"):
            return
        due = self.db.all(
            "SELECT id FROM lots WHERE raise_enabled=1 AND interval_min>0 AND (next_raise IS NULL OR next_raise<=?)",
            time.time(),
        )
        for lot in due:
            await self.raise_lot(lot["id"])

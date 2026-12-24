"""Копирование лотов владельца из его профиля FunPay в бота.

Название, цена и описание берутся с FunPay. Настройки бота (услуга, количество,
автоподнятие) не меняются, пропавшие с FunPay лоты не удаляются.
"""

import asyncio
import re
import time

from database.db import Database
from integrations.funpay import public
from services.funpay_account import FunPayAccount

EVERY = 30 * 60
DESCRIPTION_TTL = 24 * 3600
BATCH = 10


class LotSync:
    def __init__(self, db: Database, account: FunPayAccount, fetch=public.fetch, pause: float = 1.0):
        self.db, self.account, self.fetch, self.pause = db, account, fetch, pause
        self.lock = asyncio.Lock()

    @property
    def user_id(self) -> str:
        return self.db.get("funpay_user_id")

    def set_profile(self, text: str) -> None:
        found = re.fullmatch(r"(?:(?:https://)?funpay\.com/(?:en/)?users/)?(\d{1,12})/?", text)
        if not found:
            raise ValueError("нужна ссылка вида https://funpay.com/users/123456/")
        if self.user_id and self.user_id != found.group(1):
            # Лоты прежнего профиля без ваших настроек больше не нужны.
            self.db.run("DELETE FROM lots WHERE from_funpay=1 AND service_id IS NULL AND interval_min IS NULL")
        self.db.set("funpay_user_id", found.group(1))

    def state(self) -> str:
        total = self.db.one("SELECT COUNT(*) FROM lots WHERE from_funpay=1")[0]
        waiting = self.db.one("SELECT COUNT(*) FROM lots WHERE from_funpay=1 AND described_at IS NULL")[0]
        last = self.db.get("lot_sync_state") or "ещё не копировались"
        return last + (f"\nОписания ещё загружаются: {waiting} из {total}" if waiting else "")

    async def sync(self) -> str:
        """Список лотов с названиями и ценами. Описания догружает fill()."""
        async with self.lock:
            self.db.set("lot_sync_ts", str(time.time()))
            if not self.user_id and self.account.saved:
                await self.account.verify()
            if not self.user_id:
                return self._done("не знаю ваш профиль: отправьте ссылку на него")
            try:
                page = await self.fetch(f"/users/{self.user_id}/")
                if page is None:
                    return self._done("профиль не найден на FunPay")
                offers = public.parse_profile(page)
            except Exception as error:
                self.db.log("error", "lot-sync", type(error).__name__)
                return self._done(f"не удалось скопировать ({type(error).__name__})")
            if not offers:
                return self._done("в профиле нет активных лотов")
            for offer in offers:
                self.db.run(
                    "INSERT INTO lots(id,title,price,from_funpay) VALUES(?,?,?,1) ON CONFLICT(id) DO UPDATE SET "
                    "described_at=CASE WHEN title=excluded.title THEN described_at END, "
                    "title=excluded.title, price=excluded.price, from_funpay=1",
                    offer.id, offer.title[:200], offer.price)
            note = f"скопировано лотов: {len(offers)} ({time.strftime('%d.%m %H:%M')} UTC)"
            foreign = sum(o.price is None for o in offers)
            if foreign:
                note += f"; без цены (не в рублях): {foreign}"
            return self._done(note)

    def _done(self, state: str) -> str:
        self.db.set("lot_sync_state", state)
        return state

    async def fill(self) -> None:
        """Небольшая порция описаний, чтобы не нагружать FunPay."""
        lots = self.db.all(
            "SELECT id FROM lots WHERE from_funpay=1 AND (described_at IS NULL OR described_at<?) "
            "ORDER BY described_at LIMIT ?", time.time() - DESCRIPTION_TTL, BATCH)
        for lot in lots:
            page = await self.fetch(f"/lots/offer?id={int(lot['id'])}")  # ошибка прерывает порцию
            description = public.parse_description(page) if page else ""
            self.db.run(
                "UPDATE lots SET description=CASE WHEN ?='' THEN description ELSE ? END, described_at=? WHERE id=?",
                description, description[:2000], time.time(), lot["id"])
            await asyncio.sleep(self.pause)

    async def tick(self) -> None:
        if not self.db.active("lot_sync"):
            return
        known = self.user_id or self.account.saved
        if known and time.time() - float(self.db.get("lot_sync_ts") or 0) >= EVERY:
            await self.sync()
        await self.fill()

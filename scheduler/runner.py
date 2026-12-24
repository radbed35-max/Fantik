"""Фоновые задачи. Каждая в своём цикле, события обрабатываются параллельно."""

import asyncio
import logging
import time

log = logging.getLogger("scheduler")


class Scheduler:
    def __init__(self, app):
        self.app = app
        self.tasks: set[asyncio.Task] = set()
        self.jobs: set[asyncio.Task] = set()
        self.limit = asyncio.Semaphore(10)
        self.connected = True

    def fail(self, source: str, error: BaseException) -> None:
        # Только тип ошибки: в тексте исключения могут быть секреты и персональные данные.
        log.error("%s: %s", source, type(error).__name__)
        self.app.db.log("error", source, type(error).__name__)

    async def handle(self, event) -> None:
        async with self.limit:
            try:
                if not self.app.db.claim_event(event.id):
                    return
                if event.kind == "message":
                    if await asyncio.wait_for(self.app.orders.take_link(event), 90):
                        self.app.assistant.log_incoming(event)
                        await self.app.notify("message", f"💬 {event.buyer}: {event.text[:1000]}")
                    else:
                        await asyncio.wait_for(self.app.assistant.on_message(event), 90)
                elif event.kind == "order_paid":
                    await asyncio.wait_for(self.app.orders.on_paid(event), 90)
                elif event.kind in ("review", "order_confirmed"):
                    title = "⭐ Новый отзыв" if event.kind == "review" else "☑️ Покупатель подтвердил заказ"
                    await self.app.notify("order", f"{title}: {event.buyer} {event.order_id} {event.text[:500]}")
            except Exception as error:
                self.fail("event", error)

    async def poll_once(self) -> None:
        try:
            events = await asyncio.wait_for(self.app.funpay.poll(), 30)
        except Exception as error:
            if self.connected:
                self.connected = False
                self.fail("funpay", error)
                await self.app.notify("connection", "🔴 Потеряно соединение с FunPay")
            return
        if not self.connected:
            self.connected = True
            await self.app.notify("connection", "🟢 Соединение с FunPay восстановлено")
        for event in events:
            job = asyncio.create_task(self.handle(event))
            self.jobs.add(job)
            job.add_done_callback(self.jobs.discard)

    async def drain(self) -> None:
        while self.jobs:
            await asyncio.gather(*self.jobs, return_exceptions=True)

    async def backup(self) -> None:
        folder = self.app.config.data_dir / "backups"
        self.app.db.backup(folder / f"bot-{time.strftime('%Y%m%d')}.db")
        for old in sorted(folder.glob("bot-*.db"))[:-7]:
            old.unlink()

    async def loop(self, name: str, seconds: float, job) -> None:
        while True:
            try:
                await job()
            except Exception as error:
                self.fail(name, error)
            await asyncio.sleep(seconds)

    async def start(self) -> None:
        await self.app.orders.recover()
        for name, seconds, job in (
            ("poll", 6, self.poll_once),
            ("orders", 30, self.app.orders.process_new),
            ("statuses", 30, self.app.orders.check_statuses),
            ("lots", 30, self.app.lots.run_due),
            ("lot-sync", 30, self.app.lot_sync.tick),
            ("backup", 6 * 3600, self.backup),
        ):
            self.tasks.add(asyncio.create_task(self.loop(name, seconds, job)))

    async def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        try:
            await asyncio.wait_for(self.drain(), 30)
        except TimeoutError:
            log.warning("часть задач не завершилась вовремя")

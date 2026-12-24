import asyncio

from integrations.funpay.base import Event
from integrations.provider.base import ProviderError
from scheduler.runner import Scheduler


def paid(event_id="e1", order_id="A1", **params):
    return Event(event_id, "order_paid", "c1", "Иван", lot_id="1", order_id=order_id,
                 params={"link": "https://t.me/channel", **params}, price=150)


def status(app, funpay_id="A1"):
    return app.db.one("SELECT status FROM orders WHERE funpay_id=?", funpay_id)["status"]


async def test_order_runs_and_completes(app):
    await app.orders.on_paid(paid())
    assert status(app) == "in_progress"
    app.provider.complete("mock-1")
    await app.orders.check_statuses()
    assert status(app) == "completed"
    assert "отзыв" in app.funpay.sent[-1][1]


async def test_redelivery_and_parallel_events_create_one_paid_order(app):
    scheduler = Scheduler(app)
    for event_id in ("e1", "e1", "e2", "e3"):
        app.funpay.push("order_paid", id=event_id, order_id="A1", lot_id="1", params={"link": "https://t.me/c"})
    await scheduler.poll_once()
    await scheduler.drain()
    await asyncio.gather(app.orders.execute(1), app.orders.execute(1))
    assert len(app.provider.orders) == 1


async def test_timeout_is_never_resent(app):
    app.provider.lose_response = True
    await app.orders.on_paid(paid())
    assert status(app) == "unknown"
    app.provider.lose_response = False
    await app.orders.process_new()
    await app.orders.retry(1)  # находит первую операцию вместо второй отправки
    assert status(app) == "in_progress" and len(app.provider.orders) == 1


async def test_restart_during_sending(app):
    app.db.set("mod_orders", "0")
    await app.orders.on_paid(paid())
    app.db.run("UPDATE orders SET status='sending'")
    app.db.set("mod_orders", "1")
    await app.orders.recover()
    await app.orders.process_new()
    assert status(app) == "unknown" and not app.provider.orders


async def test_rejection_and_bad_parameters(app, notes):
    app.provider.fail_with = ProviderError("нет баланса")
    await app.orders.on_paid(paid())
    assert status(app) == "failed"
    await app.orders.on_paid(paid("e2", "A2", link="не ссылка"))
    assert status(app, "A2") == "attention"
    assert any("нет баланса" in n for n in notes)


async def test_emergency_stop_holds_orders(app):
    app.db.set("emergency_stop", "1")
    await app.orders.on_paid(paid())
    assert status(app) == "new" and not app.provider.orders and not app.funpay.sent
    app.db.set("emergency_stop", "0")
    await app.orders.process_new()
    assert status(app) == "in_progress"


async def test_hung_event_does_not_block_others(app):
    release = asyncio.Event()

    async def hang(event):
        await release.wait()

    app.assistant.on_message = hang
    scheduler = Scheduler(app)
    app.funpay.push("message", text="привет")
    app.funpay.push("order_paid", order_id="A1", lot_id="1", params={"link": "https://t.me/c"})
    await scheduler.poll_once()
    await asyncio.sleep(0.05)
    assert status(app) == "in_progress"
    release.set()
    await scheduler.drain()


async def test_connection_loss_and_recovery(app, notes):
    scheduler = Scheduler(app)
    app.funpay.online = False
    await scheduler.poll_once()
    await scheduler.poll_once()
    app.funpay.online = True
    await scheduler.poll_once()
    assert [n[0] for n in notes] == ["🔴", "🟢"]

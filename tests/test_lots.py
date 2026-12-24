import time

from database.db import Database


def lot(app):
    return app.db.one("SELECT * FROM lots WHERE id='1'")


async def test_schedule_and_cooldown(app):
    await app.lots.run_due()
    assert not app.funpay.raised  # не включено, интервал не угадывается
    app.db.run("UPDATE lots SET raise_enabled=1, interval_min=60")
    await app.lots.run_due()
    await app.lots.run_due()
    assert app.funpay.raised == ["1"] and lot(app)["next_raise"] > time.time() + 3500
    app.db.run("UPDATE lots SET next_raise=0")
    app.funpay.cooldown_sec = 7200
    await app.lots.run_due()
    assert lot(app)["next_raise"] > time.time() + 7100


async def test_state_survives_restart(app, tmp_path):
    app.db.run("UPDATE lots SET raise_enabled=1, interval_min=60")
    await app.lots.run_due()
    reopened = Database(tmp_path / "bot.db")
    assert reopened.one("SELECT next_raise FROM lots")["next_raise"] == lot(app)["next_raise"]
    assert app.db.claim_event("x") and not reopened.claim_event("x")

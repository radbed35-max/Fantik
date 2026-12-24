import pytest

from integrations.funpay.session import Account, parse_account
from services.funpay_account import FunPayAccount

KEY = "abc123def456ghi789jkl012mno345pq"


def page(user_id, extra=""):
    return f'<body data-app-data="{{&quot;userId&quot;:{user_id}}}">{extra}</body>'


def test_parse_account():
    assert parse_account(page(0)) is None
    assert parse_account(page(7, '<div class="user-link-name">Иван</div>')) == Account(7, "Иван")
    with pytest.raises(ValueError):
        parse_account("<html>captcha</html>")


async def test_rejected_and_unreachable(app):
    async def rejected(key):
        return None

    async def offline(key):
        raise ConnectionError(f"cookie {key}")

    app.account.check = rejected
    assert await app.account.save(KEY) == "FunPay не принял ключ"
    app.account.check = offline
    assert "ConnectionError" in await app.account.verify()
    assert all(KEY not in r["text"] for r in app.db.all("SELECT text FROM logs"))
    assert not FunPayAccount(app.db, "other-token").saved

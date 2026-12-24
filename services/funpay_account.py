"""golden_key владельца: хранится в базе зашифрованным ключом, выведенным из BOT_TOKEN."""

import base64
import hashlib
import re

from cryptography.fernet import Fernet, InvalidToken

from database.db import Database
from integrations.funpay import session

KEY_RE = re.compile(r"[A-Za-z0-9]{20,64}")


def looks_like_key(text: str) -> bool:
    """Похоже на golden_key: длинная строка из букв и цифр."""
    return bool(KEY_RE.fullmatch(text)) and any(c.isdigit() for c in text) and any(c.isalpha() for c in text)


class FunPayAccount:
    def __init__(self, db: Database, secret: str, check=session.check_golden_key):
        self.db, self.check = db, check
        self._fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(f"golden:{secret}".encode()).digest()))

    def key(self) -> str:
        try:
            return self._fernet.decrypt(self.db.get("golden_key").encode()).decode()
        except InvalidToken:
            return ""  # ключа нет или сменился BOT_TOKEN

    @property
    def saved(self) -> bool:
        return bool(self.key())

    @property
    def state(self) -> str:
        if not self.saved:
            return "golden_key не задан"
        return self.db.get("funpay_state") or "не проверен"

    async def save(self, golden_key: str) -> str:
        if not KEY_RE.fullmatch(golden_key):
            raise ValueError("это не похоже на golden_key (только буквы и цифры, обычно 32 символа)")
        self.db.set("golden_key", self._fernet.encrypt(golden_key.encode()).decode())
        self.db.set("funpay_state", "")
        return await self.verify()

    async def verify(self) -> str:
        golden_key = self.key()
        if not golden_key:
            return "golden_key не задан"
        try:
            account = await self.check(golden_key)
        except Exception as error:
            # Только тип: в тексте исключения могут оказаться заголовки запроса.
            self.db.log("error", "funpay", f"проверка ключа: {type(error).__name__}")
            state = f"не удалось проверить ({type(error).__name__})"
        else:
            if account:
                self.db.set("funpay_user_id", str(account.user_id))
                state = f"вход выполнен: {account.username or 'без имени'} (ID {account.user_id})"
            else:
                state = "FunPay не принял ключ"
        self.db.set("funpay_state", state)
        return state

    def forget(self) -> None:
        self.db.run("DELETE FROM settings WHERE key IN ('golden_key','funpay_state','fp_account')")

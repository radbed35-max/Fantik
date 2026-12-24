"""Сборка приложения из модулей."""

from dataclasses import dataclass

from config import Config
from database.db import Database
from integrations.funpay.mock import MockFunPay
from integrations.llm.client import GroqLLM
from integrations.provider.mock import MockProvider
from services.assistant import Assistant
from services.funpay_account import FunPayAccount
from services.lots.service import Lots
from services.lots.sync import LotSync
from services.notify import Notifier
from services.orders.service import Orders


@dataclass
class App:
    config: Config
    db: Database
    funpay: MockFunPay
    provider: MockProvider
    llm: GroqLLM
    notify: Notifier
    assistant: Assistant
    orders: Orders
    lots: Lots
    account: FunPayAccount
    lot_sync: LotSync


def build_app(config: Config, send_to_owner, db: Database | None = None, llm=None) -> App:
    db = db or Database(config.data_dir / "bot.db")
    funpay, provider = MockFunPay(), MockProvider()
    llm = llm or GroqLLM(config.llm_api_key, config.llm_base_url, config.llm_model)
    notify = Notifier(db, send_to_owner)
    assistant = Assistant(db, funpay, llm, notify)
    account = FunPayAccount(db, config.bot_token)
    return App(
        config, db, funpay, provider, llm, notify, assistant,
        Orders(db, provider, assistant, notify), Lots(db, funpay, notify),
        account, LotSync(db, account),
    )

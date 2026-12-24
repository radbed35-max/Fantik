"""Сборка приложения из модулей."""

from dataclasses import dataclass

from config import Config
from database.db import Database
from integrations.funpay.base import FunPayClient
from integrations.funpay.live import LiveFunPay
from integrations.funpay.mock import MockFunPay
from integrations.llm.client import GroqLLM
from integrations.provider.base import Provider
from integrations.provider.mock import MockProvider
from integrations.provider.smm import SmmPanel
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
    funpay: FunPayClient
    provider: Provider
    llm: GroqLLM
    notify: Notifier
    assistant: Assistant
    orders: Orders
    lots: Lots
    account: FunPayAccount
    lot_sync: LotSync


def build_app(config: Config, send_to_owner, db: Database | None = None, llm=None, live: bool = False) -> App:
    db = db or Database(config.data_dir / "bot.db")
    llm = llm or GroqLLM(config.llm_api_key, config.llm_base_url, config.llm_model)
    notify = Notifier(db, send_to_owner)
    account = FunPayAccount(db, config.bot_token)
    # Заглушки только для тестов: настоящим покупателям нельзя сообщать о тестовой накрутке.
    funpay = LiveFunPay(db, account) if live else MockFunPay()
    provider = SmmPanel(config.provider_url, config.provider_key) if live else MockProvider()
    assistant = Assistant(db, funpay, llm, notify)
    return App(
        config, db, funpay, provider, llm, notify, assistant,
        Orders(db, provider, assistant, notify), Lots(db, funpay, notify),
        account, LotSync(db, account),
    )

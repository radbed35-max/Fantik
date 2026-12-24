import asyncio
import logging
import sys
from logging.handlers import RotatingFileHandler

from aiogram import Bot

from app import build_app
from bot.panel import build_dispatcher
from config import Config, load_config
from scheduler.runner import Scheduler


class Redact(logging.Formatter):
    def __init__(self, secrets: list[str]):
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self.secrets = secrets

    def format(self, record):
        text = super().format(record)
        for secret in self.secrets:
            text = text.replace(secret, "***")
        return text


def setup_logging(config: Config) -> None:
    config.data_dir.mkdir(parents=True, exist_ok=True)
    handlers = [
        logging.StreamHandler(),
        RotatingFileHandler(config.data_dir / "bot.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"),
    ]
    for handler in handlers:
        handler.setFormatter(Redact(config.secrets))
    logging.basicConfig(level=logging.INFO, handlers=handlers)


async def run() -> None:
    config = load_config()
    if not config.bot_token:
        sys.exit("Не задан BOT_TOKEN. Получите токен у @BotFather и добавьте его в .env (см. .env.example).")
    setup_logging(config)
    if not config.llm_api_key:
        logging.warning("Не задан LLM_API_KEY: вопросы покупателей будут передаваться владельцу")
    bot = Bot(config.bot_token)
    app = build_app(config, lambda text: bot.send_message(config.owner_id, text), live=True)
    scheduler = Scheduler(app)
    dispatcher = build_dispatcher(app, scheduler)
    await scheduler.start()
    try:
        await dispatcher.start_polling(bot, allowed_updates=["message", "callback_query"])
    finally:
        await scheduler.stop()
        await app.funpay.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(run())

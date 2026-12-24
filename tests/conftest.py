import pytest

from app import build_app
from config import Config
from database.db import Database
from integrations.llm.client import LLMUnavailable


class FakeLLM:
    model = "fake"
    configured = True

    def __init__(self):
        self.answer = "Цена лота 150 ₽."
        self.fail = False
        self.calls = []

    async def complete(self, system, history, max_tokens):
        self.calls.append((system, history))
        if self.fail:
            raise LLMUnavailable("RateLimitError")
        return self.answer


@pytest.fixture
def llm():
    return FakeLLM()


@pytest.fixture
def notes():
    return []


@pytest.fixture
def app(tmp_path, llm, notes):
    async def send(text):
        notes.append(text)

    config = Config("123:test", 6620385107, "", "http://llm.invalid", "fake", tmp_path)
    app = build_app(config, send, db=Database(tmp_path / "bot.db"), llm=llm)
    app.db.run("INSERT INTO lots(id,title,price,description,service_id,quantity) VALUES('1','Подписчики',150,'100 подписчиков на канал','77',100)")
    return app

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_OWNER_ID = 6620385107


@dataclass(frozen=True)
class Config:
    bot_token: str
    owner_id: int
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    data_dir: Path
    provider_url: str = ""
    provider_key: str = ""

    @property
    def secrets(self) -> list[str]:
        return [s for s in (self.bot_token, self.llm_api_key, self.provider_key) if s]


def load_env_file(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def load_config() -> Config:
    load_env_file()
    env = os.environ.get
    return Config(
        bot_token=env("BOT_TOKEN", ""),
        owner_id=int(env("OWNER_ID") or DEFAULT_OWNER_ID),
        llm_api_key=env("LLM_API_KEY", ""),
        llm_base_url=env("LLM_API_BASE_URL") or "https://api.groq.com/openai/v1",
        llm_model=env("LLM_MODEL") or "openai/gpt-oss-120b",
        data_dir=Path(env("DATA_DIR") or "data"),
        provider_url=env("PROVIDER_API_URL", "").strip(),
        provider_key=env("PROVIDER_API_KEY", "").strip(),
    )

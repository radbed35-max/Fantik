"""Проверка golden_key: вход на главную страницу FunPay. Ничего на аккаунте не меняет."""

import html
import json
import re
from dataclasses import dataclass

import aiohttp
from yarl import URL as URL_

URL = "https://funpay.com/"


@dataclass(frozen=True)
class Account:
    user_id: int
    username: str


def parse_account(page: str) -> Account | None:
    """None — страница открыта без входа. ValueError — разметку не удалось разобрать."""
    found = re.search(r'<body[^>]*\sdata-app-data="([^"]*)"', page)
    if not found:
        raise ValueError("неизвестная разметка страницы")
    user_id = int(json.loads(html.unescape(found.group(1)))["userId"])
    if not user_id:
        return None
    name = re.search(r'class="user-link-name"[^>]*>([^<]+)<', page)
    return Account(user_id, html.unescape(name.group(1)).strip() if name else "")


async def fetch_home(golden_key: str) -> str:
    url = URL
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        for _ in range(4):
            headers = {"Cookie": f"golden_key={golden_key}", "User-Agent": "Mozilla/5.0"}
            async with session.get(url, headers=headers, allow_redirects=False) as response:
                if response.status in (301, 302, 303, 307, 308):
                    url = str(response.url.join(URL_(response.headers["Location"])))
                    # Ключ отправляется только на funpay.com по HTTPS.
                    if not url.startswith(URL):
                        raise ValueError("FunPay перенаправил на посторонний адрес")
                    continue
                response.raise_for_status()
                return await response.text()
    raise ValueError("слишком много перенаправлений")


async def check_golden_key(golden_key: str) -> Account | None:
    return parse_account(await fetch_home(golden_key))

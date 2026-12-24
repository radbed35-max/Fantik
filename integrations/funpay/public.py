"""Публичные страницы FunPay (без входа и без golden_key): лоты из профиля продавца."""

import html
import re
from dataclasses import dataclass

import aiohttp

BASE = "https://funpay.com"


@dataclass(frozen=True)
class Offer:
    id: str
    title: str
    price: float | None  # только рубли; в другой валюте — None


def _text(fragment: str) -> str:
    fragment = re.sub(r"<br\s*/?>\n?", "\n", fragment)
    return html.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def parse_profile(page: str) -> list[Offer]:
    if "data-app-data" not in page:
        raise ValueError("неизвестная разметка страницы FunPay")
    offers = {}
    items = re.findall(
        r'<a href="https://funpay\.com/lots/offer\?id=(\d+)" class="tc-item[^"]*"[^>]*>(.*?)</a>', page, re.S)
    for offer_id, body in items:
        title = re.search(r'class="tc-desc-text">(.*?)</div>', body, re.S)
        if not title:
            raise ValueError("неизвестная разметка лота FunPay")
        price = re.search(r'class="tc-price"[^>]*>\s*<div>([\d\s.]+)<span class="unit">₽</span>', body)
        offers[offer_id] = Offer(
            offer_id, _text(title.group(1)), float("".join(price.group(1).split())) if price else None)
    return list(offers.values())


def parse_description(page: str) -> str:
    """Подробное описание лота, а если его нет — краткое."""
    for name in ("Подробное описание", "Краткое описание"):
        found = re.search(rf"<h5>{name}</h5>\s*<div>(.*?)</div>", page, re.S)
        if found and _text(found.group(1)):
            return _text(found.group(1))
    return ""


async def fetch(path: str) -> str | None:
    """Страница funpay.com. None — такой страницы нет."""
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        async with session.get(BASE + path, headers={"User-Agent": "Mozilla/5.0"},
                               allow_redirects=False) as response:
            if response.status == 404:
                return None
            if response.status != 200:
                raise ConnectionError(f"HTTP {response.status}")
            return await response.text()

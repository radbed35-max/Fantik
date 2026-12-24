from integrations.funpay.public import Offer, parse_description, parse_profile


def item(offer_id, title, price, unit="₽"):
    return (f'<a href="https://funpay.com/lots/offer?id={offer_id}" class="tc-item">\n<div class="tc-desc">\n'
            f'<div class="tc-desc-text">{title}</div>\n</div>\n<div class="tc-price" data-s="1.5">\n'
            f'<div>{price} <span class="unit">{unit}</span></div>\n</div>\n</a>')


def profile(*items):
    return '<body data-app-data="{}">' + "".join(items)


OFFER = ('<div class="param-item"><h5>Краткое описание</h5><div>Коротко</div></div>'
         '<div class="param-item"><h5>Подробное описание</h5><div>Первая &amp; строка<br />\nВторая</div></div>')


def test_parsers():
    page = profile(item(5, "Код &amp; карта", "12 345.5"), item(6, "В евро", "3", "€"))
    assert parse_profile(page) == [Offer("5", "Код & карта", 12345.5), Offer("6", "В евро", None)]
    assert parse_description(OFFER) == "Первая & строка\nВторая"


async def test_copy_updates_lots_and_keeps_local_settings(app):
    pages = {"/users/42/": profile(item(5, "Старое", 100)), "/lots/offer?id=5": OFFER}

    async def fetch(path):
        return pages[path]

    sync = app.lot_sync
    sync.fetch, sync.pause = fetch, 0
    sync.set_profile("https://funpay.com/users/42/")
    await sync.tick()
    app.db.run("UPDATE lots SET service_id='9', quantity=5, interval_min=60 WHERE id='5'")
    pages["/users/42/"] = profile(item(5, "Новое", 200))
    assert "скопировано лотов: 1" in await sync.sync()
    await sync.fill()
    lot = app.db.one("SELECT * FROM lots WHERE id='5'")
    assert (lot["title"], lot["price"], lot["service_id"], lot["interval_min"]) == ("Новое", 200, "9", 60)
    assert lot["description"] == "Первая & строка\nВторая"
    assert app.db.one("SELECT * FROM lots WHERE id='1'")  # добавленные вручную не трогаем


async def test_unreadable_page_changes_nothing(app):
    async def fetch(path):
        return "<html>captcha</html>"

    app.lot_sync.fetch = fetch
    app.lot_sync.set_profile("42")
    assert "не удалось" in await app.lot_sync.sync()
    assert app.db.one("SELECT COUNT(*) FROM lots")[0] == 1

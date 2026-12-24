# Fantik: Telegram-панель для магазина FunPay

**FunPay и поставщик работают в тестовом режиме.** Бот не подключается к настоящему FunPay и не делает платных заказов. Настоящие Telegram и Groq работают с вашими ключами.

## Настройка
    cp .env.example .env   # заполните BOT_TOKEN и LLM_API_KEY
    chmod 600 .env

## Запуск: Docker
    docker compose up -d --build
    docker compose logs -f

## Запуск: systemd
    sudo useradd -r fantik
    sudo git clone https://github.com/radbed35-max/Fantik.git /opt/fantik && cd /opt/fantik
    sudo python3 -m venv .venv && sudo .venv/bin/pip install -r requirements.txt
    sudo cp .env.example .env && sudo nano .env
    sudo mkdir -p data && sudo chown fantik data .env && sudo chmod 600 .env
    sudo cp deploy/fantik-bot.service /etc/systemd/system/
    sudo systemctl enable --now fantik-bot
    journalctl -u fantik-bot -f

Запускайте только один экземпляр: два опрашивающих процесса с одним токеном мешают друг другу.

## Обновление
    git pull
    docker compose up -d --build                      # Docker
    sudo .venv/bin/pip install -r requirements.txt && sudo systemctl restart fantik-bot   # systemd

## Резервные копии и логи
- Копия базы создаётся при запуске и каждые 6 часов в `data/backups/`, хранится 7 дней. Копируйте эту папку и на другой сервер.
- Восстановление: остановить бота, удалить `data/bot.db-wal` и `data/bot.db-shm`, скопировать нужный файл в `data/bot.db`, запустить.
- Лог: `data/bot.log` (ротация 5 × 2 МБ).

## Как пользоваться
Напишите боту `/start`. Отвечает он только владельцу (`OWNER_ID`).
1. **Лоты** → добавить лот, затем интервал и услугу поставщика.
2. **Автоответы и ИИ** → **База знаний**: внесите подтверждённые сроки, порядок заказа и т. п.
3. **Тест ответа** проверяет ИИ без отправки покупателю.
4. **Настройки** → кнопки 🧪 имитируют сообщение и оплаченный заказ.

## Аккаунт FunPay
**Настройки** → **Аккаунт FunPay** → вставить `golden_key`. Бот удаляет сообщение с ключом, хранит ключ в базе зашифрованным (ключ шифрования выводится из `BOT_TOKEN`; после смены токена введите `golden_key` заново) и проверяет вход. `golden_key` даёт полный доступ к аккаунту.

По умолчанию включён режим «Только подготовка ответа»: сначала проверьте качество, потом выключайте.

Лимиты бесплатного Groq малы. При их превышении вопрос передаётся вам.

## Не подключено
| Что | Почему | Что нужно |
|---|---|---|
| Настоящий FunPay: заказы, сообщения, поднятие | пока проверяется только вход по `golden_key` | следующий этап разработки |
| API сайта накрутки | нет документации | адрес и документация |
| Сходство с @Fantazy_FunPaybot | бот не изучен | скриншоты |

## Тесты
    pip install -r requirements-dev.txt && pytest

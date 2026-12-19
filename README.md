# 3XUI Shop — сайт продажи VPN-подписок

[![tests](https://github.com/KirgizAzur/3XUI-Shop/actions/workflows/tests.yml/badge.svg)](https://github.com/KirgizAzur/3XUI-Shop/actions/workflows/tests.yml)

Сайт для продажи подписок **3x-ui**: регистрация, тарифы, оплата, автовыдача ключа,
личный кабинет, поддержка и админка. Telegram (бот, Mini App, вход) — опционально.

> Первый зарегистрированный пользователь становится администратором.
> Подтверждение e-mail работает при настроенном SMTP; первый админ и Telegram-аккаунты подтверждены сразу.

Скриншоты: [главная](docs/screenshots/home.png) · [тарифы](docs/screenshots/tariffs.png) · [вход](docs/screenshots/login.png) · [подписка](docs/screenshots/subscription.png) · [аналитика](docs/screenshots/admin-analytics.png)

## Возможности

- Регистрация по логину, e-mail и паролю; вход по паролю, через Telegram Login и Mini App; сброс пароля.
- Подтверждение e-mail по одноразовой ссылке (24 часа); смена e-mail с подтверждением.
- Тарифы: несколько сроков и цен в одном тарифе, часы/дни/месяцы/годы, скидки, лимиты устройств (**IP или HWID**), лимит трафика, отложенный старт, пробный период.
- Оплата: баланс, ЮKassa, CryptoBot (USDT), Heleket, Platega, ручной перевод; автовыдача и продление подписки.
- Кабинет: подписки и QR, быстрые кнопки Happ / Incy / Karing, HWID-устройства, IP, трафик, автопродление, рефералы, промокоды, тикеты.
- Админка: обзор, аналитика за 7/30/90 дней, серверы 3x-ui, тарифы с редактором сроков, заказы, подписки, промокоды, пользователи, поддержка, настройки, CSV-экспорт.
- Уведомления в Telegram и на e-mail: вход, окончание подписки, поддержка, проблемные заказы и алерты.
- Бэкапы: ручной и автоматический ZIP в Telegram, импорт ZIP или `.db`. В архив входят база и `SHOP_SECRET_KEY` — храните его как пароль.
- Безопасность: scrypt-пароли, серверные сессии, CSRF, шифрование секретов (Fernet), CSP/HSTS, проверка подписей платёжных вебхуков.

## Требования

- Ubuntu 22.04/24.04 или Debian 12 (для автоустановки), Python 3.10+.
- Панель 3x-ui с API-токеном.
- Домен и открытые порты 80/443; для оплаты — аккаунт платёжной системы (или ручной перевод).

## Установка (Ubuntu/Debian)

```bash
# одной командой
sudo bash -c "$(curl -fsSL https://raw.githubusercontent.com/KirgizAzur/3XUI-Shop/main/install.sh)"

# или из клона
git clone https://github.com/KirgizAzur/3XUI-Shop.git && cd 3XUI-Shop
sudo bash install.sh
```

Установщик ставит Python, Nginx, Certbot и зависимости, создаёт `/opt/3xui-shop`, systemd-сервис `3xui-shop`, `.env` и Nginx-конфиг.

Неинтерактивно:

```bash
sudo DOMAIN=vpn.example.com EMAIL=admin@example.com ENABLE_SSL=yes bash install.sh
sudo DOMAIN=vpn.example.com BASE_PATH=/shop EMAIL=admin@example.com ENABLE_SSL=yes bash install.sh
sudo ENABLE_NGINX=no bash install.sh   # без домена, по IP и порту
```

При публикации в `/shop` вебхуки тоже с префиксом: `https://domain/shop/webhooks/yookassa`.

После установки откройте сайт и **зарегистрируйте первый аккаунт** (он станет админом), затем:
**Серверы** → добавить 3x-ui · **Тарифы** → создать тарифы · **Настройки → Платежи** → включить оплату.

```bash
systemctl status 3xui-shop
journalctl -u 3xui-shop -f
systemctl restart 3xui-shop
```

Сброс/создание администратора:

```bash
sudo -u 3xui-shop /opt/3xui-shop/.venv/bin/python -m shopweb --create-admin you@example.com
```

## Docker

```bash
cp .env.example .env   # задайте SHOP_SECRET_KEY и SHOP_PUBLIC_URL
docker compose up -d --build
```

Сайт: `http://127.0.0.1:1488`; данные — в volume `shop_data`. Для локального HTTP: `SHOP_PUBLIC_URL=http://localhost:1488`.

## Windows / вручную

```powershell
.\run.ps1                 # создаст .venv и запустит http://127.0.0.1:1488
```

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
cp .env.example .env      # SHOP_SECRET_KEY, SHOP_PUBLIC_URL, SHOP_DATA_DIR
python -m shopweb --host 127.0.0.1 --port 1488
```

Для production — `waitress` (ставится зависимостью) и Nginx; примеры в `install.sh`.

## Настройка 3x-ui

1. В 3x-ui: **Настройки → API** → создать токен.
2. В админке сайта: **Серверы → Добавить сервер**.
3. Заполнить: название; URL панели (`https://panel.example.com:2053`, без `/panel`); API-токен; ID inbound'ов (`1` или `1,2,5`); базу ссылки подписки (`https://sub.example.com/sub/{token}`).
4. Нажать **Проверить** — появится список inbound'ов.

`{token}` — `subId` клиента, `{uuid}` — его UUID. Для VLESS Reality с `xtls-rprx-vision` укажите `flow` на странице сервера, для остальных — пусто.

## Telegram и почта

**Telegram-вход:** создайте бота у [@BotFather](https://t.me/BotFather), выполните `/setdomain` (домен без `https://` и пути), включите вход в **Настройки → Общие → Вход через Telegram**, укажите username бота без `@` и токен. Привязка аккаунта — в профиле.

**SMTP:** **Настройки → Общие → Почта для восстановления**. Используется для сброса пароля, подтверждения e-mail и писем поддержки. Без SMTP регистрация проходит без подтверждения; первый админ и Telegram-аккаунты подтверждены автоматически. Подтвердить e-mail вручную можно в карточке пользователя.

## Платежи

Вебхуки: `https://<домен>/webhooks/<провайдер>` (+ `/shop` при подпути). `SHOP_PUBLIC_URL` должен быть корректным.

| Провайдер | Webhook | Настройки |
|---|---|---|
| ЮKassa | `/webhooks/yookassa` (событие `payment.succeeded`) | Shop ID, секретный ключ; чек 54-ФЗ опционально |
| CryptoBot | `/webhooks/cryptobot` | API-токен приложения Crypto Pay; курс USDT/RUB — CoinGecko или резервный |
| Heleket | `/webhooks/heleket` | Merchant ID, API-ключ |
| Platega | `/webhooks/platega` | Merchant ID, API-ключ (`X-Secret`) |
| Ручной перевод | — | Реквизиты; подстановки `{amount}`, `{order_id}`, `{email}`; подтверждение в **Заказы** |

Если ни один способ не включён, оформление заказа недоступно.

## Обновление

```bash
cd /opt/3xui-shop
git pull --ff-only
sudo systemctl restart 3xui-shop        # или: docker compose up -d --build
```

Если менялись зависимости: `pip install -e /opt/3xui-shop` (для venv — `.venv/bin/pip`). Схема БД мигрирует при старте. Перед обновлением сделайте бэкап: **Админка → Скачать бэкап (ZIP)** или `sqlite3 /opt/3xui-shop/data/shop.db ".backup '/root/shop-backup.db'"`.

### Автообновление из админки (Docker)

В левом нижнем углу админки над логином появляется кнопка **«Обновить»**, только когда в `main` есть новый коммит. Доступна администраторам; проверка — при открытии админки (кэш 2 минуты), затем страница сама перезагружается после установки. В базе и volume данные сохраняются; при ошибке сборки/запуска возвращается предыдущий коммит.

Веб-контейнер не имеет Docker-сокета: запрос пишется в `/run/shop-updater` (mount `./updater`), а хостовый `shop-updater` (systemd path unit) делает `git fetch`/`merge --ff-only origin/main`, пересобирает образ и перезапускает контейнер.

```bash
cd /opt/3xui-shop
sudo bash deploy/install-shop-updater.sh     # один раз на хосте
```

Ручная пересборка с коммитом в сборке:

```bash
cd /opt/3xui-shop
SHOP_BUILD_COMMIT=$(git rev-parse HEAD) docker compose up -d --build --force-recreate
# если используется override: добавьте -f docker-compose.portainer.yml
```

Диагностика: `systemctl status shop-updater.path`, `journalctl -u shop-updater.service -n 50`, `/opt/3xui-shop/updater/last-update.log`. Автообновление только для Docker; для systemd обновляйте вручную.

## Переменные окружения

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `SHOP_SECRET_KEY` | генерируется | Ключ сессий и шифрования секретов |
| `SHOP_PUBLIC_URL` | — | Публичный URL (ссылки в письмах, webhook, return-url) |
| `SHOP_BASE_PATH` | — | Подкаталог, например `/shop` |
| `SHOP_BIND_HOST` / `SHOP_PORT` | `127.0.0.1` / `1488` | Адрес и порт приложения |
| `SHOP_DATA_DIR` | `./data` | Каталог данных |
| `SHOP_DB_PATH` / `SHOP_BACKUP_DIR` / `SHOP_UPLOAD_DIR` | внутри `data` | SQLite, бэкапы, загрузки |
| `SHOP_BEHIND_PROXY` | `true` | Доверять `X-Forwarded-*` |
| `SHOP_CLEANUP_ENABLED` | `true` | Фоновая очистка, алерты, автобэкапы |
| `SHOP_SECURE_COOKIES` | по URL | Ставить `Secure` на cookie |
| `SHOP_SESSION_DAYS` / `SHOP_LOG_LEVEL` | `30` / `INFO` | Сессия и логи |

`.env` читается из корня проекта и текущего каталога.

## Тесты

```bash
pip install -e ".[dev]"
pytest
```

**222 тестов**; API 3x-ui проверяется через локальный fake-сервер. Покрыты оплаты, вебхуки, выдача и продление, варианты сроков, лимиты IP/HWID, рефералы, бэкапы, подтверждение e-mail, автообновление, действия с подписками в админке.

## Частые проблемы

- **Панель недоступна:** URL без `/panel`, верный токен, доступ с сервера сайта; для самоподписанного TLS отключите проверку сертификата; разрешите IP сайта в файрволе.
- **Оплата прошла, ключ не выдан:** **Заказы → Повторить выдачу**; деньги уже учтены. Если списание с баланса не удалось — возврат автоматический.
- **Статус «Выдаём подписку»:** штатно, несколько секунд; страница обновится сама. Зависшие заказы возвращает фоновая проверка.
- **Не приходят вебхуки:** проверьте `SHOP_PUBLIC_URL`, HTTPS-сертификат и доступность `/webhooks/...`; для ЮKassa — событие `payment.succeeded`.
- **Не приходит письмо:** проверьте SMTP, «Спам», повторите на `/verify-email`; админ может подтвердить e-mail вручную в карточке пользователя.
- **Не открываются Happ / Incy / Karing:** приложение должно быть установлено; в Mini App переход идёт через браузер; на ТВ используйте QR или импорт подписки.
- **Подписка «Ждёт подключения»:** используйте ссылку именно этого ключа; для HWID включите передачу `X-HWID`; после первого подключения подождите минуту и обновите страницу.
- **Telegram `Bot domain invalid`:** `/setdomain` без `https://`, пути и порта; username и токен — от одного бота.
- **Трафик/устройства не видны:** у ожидающей подписки их нет до подключения; HWID появляются после загрузки подписки с `X-HWID`; обновите страницу.
- **Забыл пароль админа:** `sudo -u 3xui-shop /opt/3xui-shop/.venv/bin/python -m shopweb --create-admin you@example.com`.

## Происхождение и лицензия

Переработано из открытого Telegram-бота [3xui-shopbot](https://github.com/baphosa/3xui-shopbot) (автор — **baphosa**) в самостоятельный веб-сервис. Лицензия — см. [LICENSE](LICENSE).

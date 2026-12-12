# Развёртывание на сервере

В git хранится весь код приложения, миграции, автоустановщик и шаблоны инфраструктуры.
Не хранятся (и не должны храниться) секреты и рабочие данные.

## Что лежит в git

- `src/shopweb/` — весь код сайта, админки, Telegram-бота, Mini App и фоновой очистки;
- `tests/` — тесты;
- `Dockerfile`, `docker-compose.yml`, `install.sh`;
- `deploy/` — шаблоны серверной инфраструктуры:
  - `docker-compose.portainer.yml` — сеть `shared` и SMTP host-gateway;
  - `shop_smtp_proxy.py` — TCP-релей к Gmail SMTP;
  - `shop-smtp-proxy.service` — systemd-сервис релея;
  - `nginx-lk.kirgizazur.ru.conf` — пример конфигурации Nginx для домена магазина.

## Что НЕ лежит в git

- `.env` — секреты и локальные параметры;
- `.env.bak-*` — резервные копии окружения;
- база `/data/shop.db` в Docker volume `3xui-shop_shop_data`;
- загруженные логотипы `/data/uploads`;
- резервные копии БД `/data/backups`;
- сертификаты Let's Encrypt;
- Nginx-конфиг в volume `proxy_nginx_conf`, конфиг systemd и сам скрипт релея на хосте.

Эти файлы нужно отдельно бэкапить и переносить при переезде на другой сервер.

## Обновление кода

```bash
cd /opt/3xui-shop
git pull --ff-only
docker compose -f docker-compose.yml -f docker-compose.portainer.yml up -d --build
```

## Если сервер переезжает

1. Установить Docker и скопировать `.env` из защищённого хранилища.
2. Восстановить Docker volume `3xui-shop_shop_data` (БД + uploads + backups).
3. Установить Nginx-конфиг и сертификаты.
4. Установить SMTP-релей:
   ```bash
   install -m 755 deploy/shop_smtp_proxy.py /usr/local/bin/shop_smtp_proxy.py
   install -m 644 deploy/shop-smtp-proxy.service /etc/systemd/system/shop-smtp-proxy.service
   systemctl daemon-reload
   systemctl enable --now shop-smtp-proxy
   ```
5. Запустить приложение:
   ```bash
   docker compose -f docker-compose.yml -f docker-compose.portainer.yml up -d --build
   ```

## Резервная копия данных

```bash
docker run --rm \
  -v 3xui-shop_shop_data:/data \
  -v "$PWD/backups:/backup" \
  alpine sh -c 'cp /data/shop.db /backup/shop-$(date +%Y%m%d-%H%M%S).db'
```

Перед копированием БД лучше на несколько секунд остановить контейнер либо использовать SQLite backup API.

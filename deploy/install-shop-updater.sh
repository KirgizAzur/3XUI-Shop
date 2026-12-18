#!/usr/bin/env bash
# Устанавливает хостовый обработчик кнопки «Обновить» для Docker-установки.
# Запуск от root: bash deploy/install-shop-updater.sh
set -euo pipefail

APP_DIR="${SHOP_APP_DIR:-/opt/3xui-shop}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ "$(id -u)" -ne 0 ]; then
  echo "Запустите от root: sudo bash $0" >&2
  exit 1
fi
if [ ! -f "$APP_DIR/docker-compose.yml" ]; then
  echo "Не найден $APP_DIR/docker-compose.yml" >&2
  exit 1
fi

install -d -m 755 "$APP_DIR/updater"
# Веб-контейнер работает от uid 10001 (пользователь shop) и должен уметь
# писать request.json/update-cache.json; статусы пишет root.
chown 10001:10001 "$APP_DIR/updater"
chmod 755 "$APP_DIR/updater"

install -m 755 "$HERE/shop-updater.py" /usr/local/sbin/3xui-shop-updater
install -m 644 "$HERE/shop-updater.service" /etc/systemd/system/shop-updater.service
install -m 644 "$HERE/shop-updater.path" /etc/systemd/system/shop-updater.path

systemctl daemon-reload
systemctl enable --now shop-updater.path
systemctl status shop-updater.path --no-pager --lines=0
echo "Готово. Обработчик обновлений установлен: shop-updater.path"

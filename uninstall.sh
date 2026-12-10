#!/usr/bin/env bash
# Удаление 3XUI Shop.
#   sudo bash uninstall.sh            — удалить сервис и Nginx, данные сохранить
#   sudo bash uninstall.sh --purge    — удалить всё, включая базу данных
#   sudo bash uninstall.sh --yes      — без вопросов
set -euo pipefail

INSTALL_DIR="${INSTALL_DIR:-/opt/3xui-shop}"
SERVICE_NAME="3xui-shop"
SERVICE_USER="${SERVICE_USER:-3xui-shop}"
PURGE="no"
ASSUME_YES="no"

for arg in "$@"; do
  case "$arg" in
    --purge) PURGE="yes" ;;
    --yes|-y) ASSUME_YES="yes" ;;
    *) echo "Неизвестный аргумент: $arg"; exit 2 ;;
  esac
done

[ "$(id -u)" -eq 0 ] || { echo "Запустите от root: sudo bash uninstall.sh"; exit 1; }

if [ "$ASSUME_YES" != "yes" ]; then
  echo "Будет удалён сервис $SERVICE_NAME и конфигурация Nginx."
  if [ "$PURGE" = "yes" ]; then
    echo "ВНИМАНИЕ: каталог $INSTALL_DIR и база данных будут удалены безвозвратно."
  else
    echo "Данные в $INSTALL_DIR/data сохранятся."
  fi
  read -rp "Продолжить? [y/N]: " answer
  case "$answer" in [yY]*) ;; *) echo "Отменено"; exit 0 ;; esac
fi

if systemctl list-unit-files | grep -q "^$SERVICE_NAME.service"; then
  systemctl stop "$SERVICE_NAME" 2>/dev/null || true
  systemctl disable "$SERVICE_NAME" 2>/dev/null || true
  rm -f "/etc/systemd/system/$SERVICE_NAME.service"
  systemctl daemon-reload
  echo "✓ Сервис остановлен и удалён"
fi

if [ -f "/etc/nginx/sites-available/$SERVICE_NAME" ]; then
  rm -f "/etc/nginx/sites-enabled/$SERVICE_NAME" "/etc/nginx/sites-available/$SERVICE_NAME"
  nginx -t >/dev/null 2>&1 && systemctl reload nginx || true
  echo "✓ Конфигурация Nginx удалена"
fi

if [ "$PURGE" = "yes" ]; then
  rm -rf "$INSTALL_DIR"
  if id -u "$SERVICE_USER" >/dev/null 2>&1; then
    userdel "$SERVICE_USER" 2>/dev/null || true
  fi
  echo "✓ Каталог и пользователь удалены"
else
  echo "✓ Данные сохранены: $INSTALL_DIR/data"
  echo "  Полное удаление: sudo bash uninstall.sh --purge"
fi

echo "Готово. Сертификаты Let's Encrypt при необходимости удалите через certbot delete."

#!/usr/bin/env bash
# =============================================================================
#  3XUI Shop — установщик для Ubuntu/Debian
#
#  Быстрый старт (из клонированного репозитория):
#      sudo bash install.sh
#
#  Одной командой (скачает исходники с GitHub):
#      sudo bash -c "$(curl -fsSL https://raw.githubusercontent.com/KirgizAzur/3XUI-Shop/main/install.sh)"
#
#  Неинтерактивно:
#      sudo DOMAIN=vpn.example.com EMAIL=admin@example.com ENABLE_SSL=yes bash install.sh
#
#  Переменные:
#      DOMAIN            домен сайта (пусто — доступ по IP:PORT без Nginx)
#      LETSENCRYPT_EMAIL e-mail для Let's Encrypt (необязателен)
#      ENABLE_SSL        yes/no (по умолчанию yes при наличии домена)
#      ENABLE_NGINX      yes/no (по умолчанию yes при наличии домена)
#      INSTALL_DIR       каталог установки (по умолчанию /opt/3xui-shop)
#      PORT              внутренний порт приложения (по умолчанию 1488)
#      SERVICE_USER      системный пользователь (по умолчанию 3xui-shop)
#      BASE_PATH         подпуть сайта: пусто или /shop
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" 2>/dev/null && pwd || pwd)"
INSTALL_DIR="${INSTALL_DIR:-/opt/3xui-shop}"
PORT="${PORT:-1488}"
SERVICE_USER="${SERVICE_USER:-3xui-shop}"
SERVICE_NAME="3xui-shop"
DOMAIN="${DOMAIN:-}"
LETSENCRYPT_EMAIL="${LETSENCRYPT_EMAIL:-${EMAIL:-}}"
ENABLE_SSL="${ENABLE_SSL:-}"
ENABLE_NGINX="${ENABLE_NGINX:-}"
BASE_PATH="${BASE_PATH:-}"

C_RESET='\033[0m'; C_GREEN='\033[32m'; C_YELLOW='\033[33m'; C_RED='\033[31m'; C_CYAN='\033[36m'; C_BOLD='\033[1m'
info()  { echo -e "${C_CYAN}▸${C_RESET} $*"; }
ok()    { echo -e "${C_GREEN}✓${C_RESET} $*"; }
warn()  { echo -e "${C_YELLOW}!${C_RESET} $*"; }
fail()  { echo -e "${C_RED}✗${C_RESET} $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "Запустите установщик от root: sudo bash install.sh"
command -v apt-get >/dev/null 2>&1 || fail "Поддерживаются только Debian/Ubuntu (нужен apt-get)."

echo
echo -e "${C_BOLD} 3XUI Shop — установка сайта продажи VPN-подписок${C_RESET}"
echo " ------------------------------------------------------"

# --- Интерактивные вопросы ---------------------------------------------------
if [ -t 0 ]; then
  if [ -z "$DOMAIN" ]; then
    read -rp "Домен сайта (Enter — без домена, доступ по IP:порт): " DOMAIN
  fi
  if [ "$INSTALL_DIR" = "/opt/3xui-shop" ]; then
    read -rp "Каталог установки [$INSTALL_DIR]: " answer
    [ -n "${answer:-}" ] && INSTALL_DIR="$answer"
  fi
  if [ -n "$DOMAIN" ] && [ -z "$ENABLE_NGINX" ]; then
    read -rp "Настроить Nginx + HTTPS? [Y/n]: " answer
    case "${answer:-Y}" in [nN]*) ENABLE_NGINX=no ;; *) ENABLE_NGINX=yes ;; esac
  fi
  if [ -n "$DOMAIN" ] && [ "${ENABLE_NGINX:-yes}" = "yes" ] && [ -z "$ENABLE_SSL" ]; then
    read -rp "Выпустить SSL-сертификат Let's Encrypt? [Y/n]: " answer
    case "${answer:-Y}" in [nN]*) ENABLE_SSL=no ;; *) ENABLE_SSL=yes ;; esac
  fi
  if [ -n "$DOMAIN" ] && [ "${ENABLE_SSL:-no}" = "yes" ] && [ -z "$LETSENCRYPT_EMAIL" ]; then
    read -rp "E-mail для Let's Encrypt: " LETSENCRYPT_EMAIL
  fi
fi

[ -n "$DOMAIN" ] || DOMAIN=""
# Приводим домен к виду example.com (без схемы и пути).
DOMAIN="${DOMAIN#http://}"
DOMAIN="${DOMAIN#https://}"
DOMAIN="${DOMAIN%%/*}"
if [ -n "$DOMAIN" ]; then
  ENABLE_NGINX="${ENABLE_NGINX:-yes}"
  ENABLE_SSL="${ENABLE_SSL:-yes}"
else
  ENABLE_NGINX="${ENABLE_NGINX:-no}"
  ENABLE_SSL="no"
fi

# Подпуть имеет смысл только за Nginx.
if [ -t 0 ] && [ -n "$DOMAIN" ] && [ "$ENABLE_NGINX" = "yes" ] && [ -z "$BASE_PATH" ]; then
  read -rp "Разместить сайт в подкаталоге /shop? [y/N]: " answer
  case "${answer:-N}" in [yY]*) BASE_PATH="/shop" ;; *) BASE_PATH="" ;; esac
fi
if [ -n "$BASE_PATH" ]; then
  case "$BASE_PATH" in /*) ;; *) BASE_PATH="/$BASE_PATH" ;; esac
  BASE_PATH="${BASE_PATH%/}"
  if ! printf '%s' "$BASE_PATH" | grep -Eq '^/[A-Za-z0-9_-]+$'; then
    fail "Некорректный BASE_PATH '$BASE_PATH'. Используйте, например, /shop."
  fi
fi
if [ -n "$BASE_PATH" ] && [ "$ENABLE_NGINX" != "yes" ]; then
  warn "BASE_PATH задан, но Nginx отключён. Сайт будет открываться в корне."
  BASE_PATH=""
fi

# --- Пакеты -----------------------------------------------------------------
info "Устанавливаю системные пакеты…"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
PACKAGES=(python3 python3-venv python3-pip rsync curl ca-certificates openssl)
[ "$ENABLE_NGINX" = "yes" ] && PACKAGES+=(nginx)
[ "$ENABLE_SSL" = "yes" ] && PACKAGES+=(certbot python3-certbot-nginx)
apt-get install -y -qq "${PACKAGES[@]}" >/dev/null
ok "Пакеты установлены"

# --- Исходники --------------------------------------------------------------
# Скрипт можно запускать из клонированного репозитория или одной командой:
#   sudo bash -c "$(curl -fsSL https://raw.githubusercontent.com/KirgizAzur/3XUI-Shop/main/install.sh)"
# Во втором случае исходников рядом нет — скачиваем архив с GitHub.
SOURCE_TMP=""
if [ ! -f "$SCRIPT_DIR/pyproject.toml" ] || [ ! -d "$SCRIPT_DIR/src/shopweb" ]; then
  SOURCE_TMP="$(mktemp -d)"
  trap 'rm -rf "${SOURCE_TMP:-}"' EXIT
  info "Скачиваю исходники 3XUI Shop с GitHub…"
  ARCHIVE="$SOURCE_TMP/source.tar.gz"
  DOWNLOADED="no"
  for branch in "${REPO_BRANCH:-main}" master; do
    if curl -fsSL "https://github.com/KirgizAzur/3XUI-Shop/archive/refs/heads/${branch}.tar.gz" -o "$ARCHIVE"; then
      DOWNLOADED="yes"
      break
    fi
  done
  [ "$DOWNLOADED" = "yes" ] || fail "Не удалось скачать исходники с GitHub. Проверьте доступ в интернет."
  tar -xzf "$ARCHIVE" -C "$SOURCE_TMP"
  EXTRACTED="$(find "$SOURCE_TMP" -mindepth 1 -maxdepth 1 -type d -name '3XUI-Shop-*' | head -n 1)"
  [ -n "$EXTRACTED" ] || fail "Не удалось распаковать архив с исходниками."
  SCRIPT_DIR="$EXTRACTED"
  ok "Исходники загружены"
fi

# --- Пользователь и каталог --------------------------------------------------
if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --home "$INSTALL_DIR" --shell /usr/sbin/nologin "$SERVICE_USER"
  ok "Создан пользователь $SERVICE_USER"
fi

mkdir -p "$INSTALL_DIR" "$INSTALL_DIR/data"
if [ "$(realpath "$SCRIPT_DIR")" != "$(realpath "$INSTALL_DIR")" ]; then
  info "Копирую файлы в $INSTALL_DIR…"
  rsync -a --delete \
    --exclude '.git' --exclude '.venv' --exclude 'venv' --exclude '__pycache__' \
    --exclude '*.pyc' --exclude '*.egg-info' --exclude 'build' --exclude 'dist' \
    --exclude 'data' --exclude 'data-*' --exclude '.env' --exclude '.shop_secret' \
    --exclude '*.db' --exclude '*.db-wal' --exclude '*.db-shm' --exclude 'tests' \
    "$SCRIPT_DIR"/ "$INSTALL_DIR"/
  ok "Файлы скопированы"
else
  info "Проект уже находится в $INSTALL_DIR"
fi

chown -R "$SERVICE_USER":"$SERVICE_USER" "$INSTALL_DIR"
chmod 750 "$INSTALL_DIR/data"

# --- Виртуальное окружение ---------------------------------------------------
info "Создаю Python-окружение и устанавливаю зависимости…"
if [ ! -x "$INSTALL_DIR/.venv/bin/python" ]; then
  python3 -m venv "$INSTALL_DIR/.venv"
fi
"$INSTALL_DIR/.venv/bin/python" -m pip install --upgrade pip setuptools wheel -q
"$INSTALL_DIR/.venv/bin/python" -m pip install -e "$INSTALL_DIR" -q
ok "Зависимости установлены"

# --- .env -------------------------------------------------------------------
if [ ! -f "$INSTALL_DIR/.env" ]; then
  SECRET="$("$INSTALL_DIR/.venv/bin/python" -c 'import secrets; print(secrets.token_hex(32))')"
  if [ -n "$DOMAIN" ]; then
    if [ "$ENABLE_SSL" = "yes" ]; then PUBLIC_URL="https://$DOMAIN$BASE_PATH"; else PUBLIC_URL="http://$DOMAIN$BASE_PATH"; fi
  else
    IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
    [ -n "$IP" ] || IP="127.0.0.1"
    PUBLIC_URL="http://$IP:$PORT"
  fi
  cat > "$INSTALL_DIR/.env" <<EOF
# Создано установщиком $(date '+%Y-%m-%d %H:%M:%S')
SHOP_SECRET_KEY=$SECRET
SHOP_ROOT=$INSTALL_DIR
SHOP_PUBLIC_URL=$PUBLIC_URL
SHOP_BASE_PATH=$BASE_PATH
SHOP_BIND_HOST=$([ "$ENABLE_NGINX" = "yes" ] && echo 127.0.0.1 || echo 0.0.0.0)
SHOP_PORT=$PORT
SHOP_BEHIND_PROXY=$([ "$ENABLE_NGINX" = "yes" ] && echo true || echo false)
SHOP_SECURE_COOKIES=$([ "$ENABLE_SSL" = "yes" ] && echo true || echo false)
SHOP_DATA_DIR=$INSTALL_DIR/data
SHOP_DB_PATH=$INSTALL_DIR/data/shop.db
SHOP_BACKUP_DIR=$INSTALL_DIR/data/backups
SHOP_LOG_LEVEL=INFO
EOF
  chmod 600 "$INSTALL_DIR/.env"
  ok "Настройки сохранены в $INSTALL_DIR/.env"
else
  warn "Файл .env уже существует — оставляю остальные настройки без изменений"
  if grep -q '^SHOP_BASE_PATH=' "$INSTALL_DIR/.env"; then
    sed -i 's#^SHOP_BASE_PATH=.*#SHOP_BASE_PATH='"$BASE_PATH"'#' "$INSTALL_DIR/.env"
  else
    printf 'SHOP_BASE_PATH=%s\n' "$BASE_PATH" >> "$INSTALL_DIR/.env"
  fi
fi

chown "$SERVICE_USER":"$SERVICE_USER" "$INSTALL_DIR/.env"

# --- systemd ----------------------------------------------------------------
info "Создаю systemd-сервис…"
cat > "/etc/systemd/system/$SERVICE_NAME.service" <<EOF
[Unit]
Description=3XUI Shop — сайт продажи VPN-подписок
After=network.target

[Service]
Type=simple
User=$SERVICE_USER
Group=$SERVICE_USER
WorkingDirectory=$INSTALL_DIR
EnvironmentFile=$INSTALL_DIR/.env
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONUNBUFFERED=1
ExecStart=$INSTALL_DIR/.venv/bin/python -m shopweb
Restart=always
RestartSec=3
TimeoutStopSec=20
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ReadWritePaths=$INSTALL_DIR/data

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable "$SERVICE_NAME" >/dev/null 2>&1 || true
systemctl restart "$SERVICE_NAME"
ok "Сервис запущен"

# --- Nginx ------------------------------------------------------------------
if [ "$ENABLE_NGINX" = "yes" ]; then
  info "Настраиваю Nginx для $DOMAIN${BASE_PATH}…"
  if [ -n "$BASE_PATH" ]; then
    cat > "/etc/nginx/sites-available/$SERVICE_NAME" <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;

    client_max_body_size 4m;

    # Сайт опубликован в подкаталоге $BASE_PATH.
    location = / {
        return 302 $BASE_PATH/;
    }
    location = $BASE_PATH {
        return 301 $BASE_PATH/;
    }

    location $BASE_PATH/ {
        proxy_pass http://127.0.0.1:$PORT/;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$host;
        proxy_set_header X-Forwarded-Prefix $BASE_PATH;
        proxy_read_timeout 120s;
        proxy_connect_timeout 15s;
    }
}
EOF
  else
    cat > "/etc/nginx/sites-available/$SERVICE_NAME" <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;

    client_max_body_size 4m;

    location / {
        proxy_pass http://127.0.0.1:$PORT/;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Prefix "";
        proxy_read_timeout 120s;
        proxy_connect_timeout 15s;
    }
}
EOF
  fi
  ln -sf "/etc/nginx/sites-available/$SERVICE_NAME" "/etc/nginx/sites-enabled/$SERVICE_NAME"
  if nginx -t >/dev/null 2>&1; then
    systemctl reload nginx
    ok "Nginx настроен"
  else
    fail "Nginx вернул ошибку конфигурации: проверьте /etc/nginx/sites-available/$SERVICE_NAME"
  fi

  if [ "$ENABLE_SSL" = "yes" ]; then
    ssl_fallback() {
      warn "Сайт останется на HTTP. Позже можно выпустить сертификат вручную:"
      warn "  certbot --nginx -d $DOMAIN"
      sed -i 's#^SHOP_PUBLIC_URL=.*#SHOP_PUBLIC_URL=http://'"$DOMAIN$BASE_PATH"'#' "$INSTALL_DIR/.env"
      sed -i 's#^SHOP_SECURE_COOKIES=.*#SHOP_SECURE_COOKIES=false#' "$INSTALL_DIR/.env"
      systemctl restart "$SERVICE_NAME"
      PUBLIC_URL="http://$DOMAIN$BASE_PATH"
    }
    if [ -n "$LETSENCRYPT_EMAIL" ]; then
      info "Выпускаю SSL-сертификат Let's Encrypt для $DOMAIN…"
      CERTBOT_ARGS=(--nginx -d "$DOMAIN" --non-interactive --agree-tos -m "$LETSENCRYPT_EMAIL" --redirect)
    else
      warn "E-mail для Let's Encrypt не указан — пробую выпустить сертификат без e-mail."
      warn "Уведомления об истечении сертификата приходить не будут."
      CERTBOT_ARGS=(--nginx -d "$DOMAIN" --non-interactive --agree-tos --register-unsafely-without-email --redirect)
    fi
    CERTBOT_LOG="/tmp/3xui-shop-certbot.log"
    if certbot "${CERTBOT_ARGS[@]}" >"$CERTBOT_LOG" 2>&1; then
      ok "HTTPS включён"
      sed -i 's#^SHOP_PUBLIC_URL=.*#SHOP_PUBLIC_URL=https://'"$DOMAIN$BASE_PATH"'#' "$INSTALL_DIR/.env"
      sed -i 's#^SHOP_SECURE_COOKIES=.*#SHOP_SECURE_COOKIES=true#' "$INSTALL_DIR/.env"
      systemctl restart "$SERVICE_NAME"
      PUBLIC_URL="https://$DOMAIN$BASE_PATH"
    else
      warn "Certbot не смог выпустить сертификат. Причина:"
      tail -n 20 "$CERTBOT_LOG" 2>/dev/null || true
      warn "Проверьте, что домен $DOMAIN указывает на этот сервер и порт 80 открыт."
      ssl_fallback
    fi
  else
    PUBLIC_URL="http://$DOMAIN$BASE_PATH"
    sed -i 's#^SHOP_PUBLIC_URL=.*#SHOP_PUBLIC_URL=http://'"$DOMAIN$BASE_PATH"'#' "$INSTALL_DIR/.env"
    sed -i 's#^SHOP_SECURE_COOKIES=.*#SHOP_SECURE_COOKIES=false#' "$INSTALL_DIR/.env"
    systemctl restart "$SERVICE_NAME"
  fi
else
  PUBLIC_URL="$(grep -E '^SHOP_PUBLIC_URL=' "$INSTALL_DIR/.env" | head -n1 | cut -d= -f2-)"
fi

# --- Проверка ----------------------------------------------------------------
info "Проверяю, что приложение отвечает…"
ready="no"
for _ in $(seq 1 25); do
  if curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then ready="yes"; break; fi
  sleep 1
done
if [ "$ready" != "yes" ]; then
  warn "Приложение пока не отвечает. Последние строки журнала:"
  journalctl -u "$SERVICE_NAME" -n 25 --no-pager || true
  fail "Проверьте журнал: journalctl -u $SERVICE_NAME -f"
fi
ok "Приложение отвечает"

echo
echo "=============================================================="
echo -e "${C_GREEN}${C_BOLD} Установка завершена!${C_RESET}"
echo "=============================================================="
echo " Сайт:            $PUBLIC_URL"
echo " Каталог:         $INSTALL_DIR"
echo " База данных:     $INSTALL_DIR/data/shop.db"
echo " Сервис:          systemctl status $SERVICE_NAME"
echo " Журнал:          journalctl -u $SERVICE_NAME -f"
echo
echo " Первый зарегистрированный пользователь становится"
echo " администратором сайта. Откройте сайт и создайте аккаунт."
echo
echo " Сброс пароля администратора:"
echo "   sudo -u $SERVICE_USER $INSTALL_DIR/.venv/bin/python -m shopweb \\"
echo "     --create-admin you@example.com"
echo
echo " Файл настроек: $INSTALL_DIR/.env"
echo " После изменения настроек: systemctl restart $SERVICE_NAME"
echo "=============================================================="
echo

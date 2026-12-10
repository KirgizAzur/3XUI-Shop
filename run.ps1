# Локальный запуск на Windows для разработки.
#
#   .\run.ps1
#
# Скрипт создаёт .venv, устанавливает зависимости и запускает сайт на
# http://127.0.0.1:1488. Для продакшена используйте install.sh на Linux.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

if (-not (Test-Path "$root\.venv\Scripts\python.exe")) {
    Write-Host "Создаю виртуальное окружение..." -ForegroundColor Cyan
    python -m venv "$root\.venv"
}

& "$root\.venv\Scripts\python.exe" -m pip install --upgrade pip setuptools wheel --quiet
& "$root\.venv\Scripts\python.exe" -m pip install -e ".[dev]" --quiet

if (-not $env:SHOP_DATA_DIR) {
    $env:SHOP_DATA_DIR = "$root\data"
}
if (-not $env:SHOP_PUBLIC_URL) {
    $env:SHOP_PUBLIC_URL = "http://127.0.0.1:1488"
}
if (-not $env:SHOP_SECRET_KEY) {
    $env:SHOP_SECRET_KEY = "dev-only-secret-change-me-0123456789abcdef"
}
# Локально работаем по HTTP — не ставим Secure-cookie, иначе вход не сохранится.
$env:SHOP_SECURE_COOKIES = "false"
$env:SHOP_BEHIND_PROXY = "false"

Write-Host ""
Write-Host " 3XUI Shop: http://127.0.0.1:1488" -ForegroundColor Green
Write-Host " Первый зарегистрированный пользователь — администратор." -ForegroundColor DarkGray
Write-Host ""

& "$root\.venv\Scripts\python.exe" -m shopweb --host 127.0.0.1 --port 1488

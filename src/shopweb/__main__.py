"""Точка входа: python -m shopweb [--host ...] [--port ...]."""

from __future__ import annotations

import argparse
import getpass
import sys

from . import auth, config, db


def create_admin(email: str, password: str | None = None) -> int:
    db.init_db()
    email = email.strip().lower()
    if not email or "@" not in email:
        print("Укажите корректный e-mail")
        return 2
    if not password:
        password = getpass.getpass("Пароль администратора: ")
        confirm = getpass.getpass("Повторите пароль: ")
        if password != confirm:
            print("Пароли не совпадают")
            return 2
    problems = auth.password_problems(password)
    if problems:
        print("; ".join(problems))
        return 2
    user = db.get_user_by_email(email)
    if user:
        db.update_user(
            int(user["id"]),
            is_admin=1,
            password_hash=auth.hash_password(password),
            password_changed_at=db.utcnow(),
            has_password=1,
        )
        print(f"Пользователь {email} назначен администратором, пароль обновлён.")
        print(f"Логин: {user.get('username') or email.split('@')[0]}")
        return 0
    user, _ = db.create_user(email, auth.hash_password(password), name="Администратор")
    if not user:
        print("Не удалось создать пользователя")
        return 1
    db.update_user(int(user["id"]), is_admin=1)
    print(f"Администратор {email} создан. Логин: {user['username']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="3XUI Shop — сайт продажи VPN-подписок")
    parser.add_argument("--host", default=config.BIND_HOST, help="адрес прослушивания")
    parser.add_argument("--port", type=int, default=config.PORT, help="порт")
    parser.add_argument("--create-admin", metavar="EMAIL", help="создать/назначить администратора")
    parser.add_argument("--password", help="пароль для --create-admin (иначе спросит)")
    parser.add_argument("--init-db", action="store_true", help="инициализировать базу и выйти")
    parser.add_argument("--version", action="store_true", help="показать версию")
    args = parser.parse_args(argv)

    if args.version:
        from . import __version__

        print(f"3XUI Shop {__version__}")
        return 0
    if args.init_db:
        db.init_db()
        print(f"База данных: {config.DB_PATH}")
        return 0
    if args.create_admin:
        return create_admin(args.create_admin, args.password)

    from . import create_app
    from .provisioning import start_activation_worker

    app = create_app()
    start_activation_worker()
    try:
        from waitress import serve
    except ImportError:
        print("waitress не установлен, использую встроенный сервер Flask (только для разработки)")
        app.run(host=args.host, port=args.port, debug=False)
        return 0

    print(f"3XUI Shop запущен: http://{args.host}:{args.port}")
    print(f"База данных: {config.DB_PATH}")
    serve(
        app,
        host=args.host,
        port=args.port,
        threads=8,
        channel_timeout=120,
        clear_untrusted_proxy_headers=False,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

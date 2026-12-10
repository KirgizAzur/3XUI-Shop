"""Отправка писем через SMTP (сброс пароля)."""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, parseaddr

from . import db

logger = logging.getLogger(__name__)


def smtp_configured() -> bool:
    return bool(
        db.get_setting("smtp_host").strip()
        and (db.get_setting("smtp_from").strip() or db.get_setting("smtp_user").strip())
    )


def send_password_reset(to_email: str, reset_url: str) -> bool:
    if not smtp_configured():
        return False
    host = db.get_setting("smtp_host").strip()
    try:
        port = int(db.get_setting("smtp_port", "587") or 587)
    except ValueError:
        port = 587
    user = db.get_setting("smtp_user").strip()
    password = db.get_setting("smtp_password")
    sender = db.get_setting("smtp_from").strip() or user
    sender = parseaddr(sender)[1] or sender
    brand = db.get_setting("brand_name", "3XUI Shop")
    ttl = db.get_setting("reset_link_ttl_minutes", "60") or "60"

    message = EmailMessage()
    message["Subject"] = f"Восстановление пароля — {brand}"
    message["From"] = formataddr((brand, sender))
    message["To"] = to_email
    message.set_content(
        f"Здравствуйте!\n\n"
        f"Вы запросили восстановление пароля на сайте {brand}.\n"
        f"Ссылка действует {ttl} минут:\n\n{reset_url}\n\n"
        f"Если вы не запрашивали восстановление, просто проигнорируйте письмо.\n"
    )
    message.add_alternative(
        f"""<!doctype html>
<html lang="ru"><body style="margin:0;background:#070b14;font-family:Arial,sans-serif;color:#e8eefc">
  <div style="max-width:560px;margin:0 auto;padding:32px 20px">
    <div style="background:#0d1424;border:1px solid #1c2942;border-radius:16px;padding:28px">
      <h1 style="margin:0 0 12px;font-size:22px">{brand}</h1>
      <p style="color:#a9b6d3;line-height:1.6">Вы запросили восстановление пароля.</p>
      <p style="margin:24px 0">
        <a href="{reset_url}" style="display:inline-block;background:#5b8cff;color:#fff;text-decoration:none;padding:12px 22px;border-radius:10px;font-weight:bold">Задать новый пароль</a>
      </p>
      <p style="color:#7d8bab;font-size:12px;line-height:1.6">Ссылка действует {ttl} минут. Если вы не запрашивали восстановление, проигнорируйте письмо.</p>
    </div>
  </div>
</body></html>""",
        subtype="html",
    )

    try:
        context = ssl.create_default_context()
        if db.get_setting("smtp_ssl") == "1":
            with smtplib.SMTP_SSL(host, port, timeout=15, context=context) as server:
                if user and password:
                    server.login(user, password)
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=15) as server:
                server.ehlo()
                if db.get_setting("smtp_tls") == "1":
                    server.starttls(context=context)
                    server.ehlo()
                if user and password:
                    server.login(user, password)
                server.send_message(message)
    except (OSError, smtplib.SMTPException):
        logger.exception("Не удалось отправить письмо восстановления")
        return False
    return True

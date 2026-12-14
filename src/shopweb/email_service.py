"""Отправка писем через SMTP: сброс пароля и ответы поддержки."""

from __future__ import annotations

import html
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


def _send_message(message: EmailMessage, error_context: str) -> bool:
    host = db.get_setting("smtp_host").strip()
    if not host:
        return False
    try:
        port = int(db.get_setting("smtp_port", "587") or 587)
    except ValueError:
        port = 587
    user = db.get_setting("smtp_user").strip()
    password = db.get_setting("smtp_password")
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
        logger.exception(error_context)
        return False
    return True


def send_password_reset(to_email: str, reset_url: str) -> bool:
    if not smtp_configured():
        return False
    user = db.get_setting("smtp_user").strip()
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
        "Если вы не запрашивали восстановление, просто проигнорируйте письмо.\n"
    )
    message.add_alternative(
        f"""<!doctype html>
<html lang="ru"><body style="margin:0;background:#070b14;font-family:Arial,sans-serif;color:#e8eefc">
  <div style="max-width:560px;margin:0 auto;padding:32px 20px">
    <div style="background:#0d1424;border:1px solid #1c2942;border-radius:16px;padding:28px">
      <h1 style="margin:0 0 12px;font-size:22px">{html.escape(brand)}</h1>
      <p style="color:#a9b6d3;line-height:1.6">Вы запросили восстановление пароля.</p>
      <p style="margin:24px 0">
        <a href="{html.escape(reset_url, quote=True)}" style="display:inline-block;background:#5b8cff;color:#fff;text-decoration:none;padding:12px 22px;border-radius:10px;font-weight:bold">Задать новый пароль</a>
      </p>
      <p style="color:#7d8bab;font-size:12px;line-height:1.6">Ссылка действует {html.escape(ttl)} минут. Если вы не запрашивали восстановление, проигнорируйте письмо.</p>
    </div>
  </div>
</body></html>""",
        subtype="html",
    )

    return _send_message(message, "Не удалось отправить письмо восстановления пароля")


def send_email_verification(
    to_email: str,
    verify_url: str,
    *,
    purpose: str = "register",
    ttl_minutes: int = 1440,
) -> bool:
    """Отправляет письмо со ссылкой подтверждения e-mail."""
    if not smtp_configured():
        return False
    user = db.get_setting("smtp_user").strip()
    sender = db.get_setting("smtp_from").strip() or user
    sender = parseaddr(sender)[1] or sender
    brand = db.get_setting("brand_name", "3XUI Shop")
    is_change = purpose == "change"
    hours = max(1, int(ttl_minutes) // 60)
    title = "Подтверждение нового e-mail" if is_change else "Подтверждение e-mail"
    lead = (
        "Вы изменили e-mail в личном кабинете. Подтвердите новый адрес, "
        "пока текущий e-mail остаётся активным."
        if is_change
        else "Спасибо за регистрацию! Подтвердите e-mail, чтобы завершить создание аккаунта."
    )

    message = EmailMessage()
    message["Subject"] = f"{title} — {brand}"
    message["From"] = formataddr((brand, sender))
    message["To"] = to_email
    message.set_content(
        f"Здравствуйте!\n\n"
        f"{lead}\n\n"
        f"Ссылка действует {hours} ч.:\n\n{verify_url}\n\n"
        "Если вы не совершали это действие, просто проигнорируйте письмо.\n"
    )
    message.add_alternative(
        f"""<!doctype html>
<html lang="ru"><body style="margin:0;background:#070b14;font-family:Arial,sans-serif;color:#e8eefc">
  <div style="max-width:560px;margin:0 auto;padding:32px 20px">
    <div style="background:#0d1424;border:1px solid #1c2942;border-radius:16px;padding:28px">
      <h1 style="margin:0 0 12px;font-size:22px">{html.escape(brand)}</h1>
      <p style="color:#a9b6d3;line-height:1.6">{html.escape(lead)}</p>
      <p style="margin:24px 0">
        <a href="{html.escape(verify_url, quote=True)}" style="display:inline-block;background:#5b8cff;color:#fff;text-decoration:none;padding:12px 22px;border-radius:10px;font-weight:bold">Подтвердить e-mail</a>
      </p>
      <p style="color:#7d8bab;font-size:12px;line-height:1.6">Ссылка действует {hours} ч. Если вы не совершали это действие, проигнорируйте письмо.</p>
    </div>
  </div>
</body></html>""",
        subtype="html",
    )
    return _send_message(message, "Не удалось отправить письмо подтверждения e-mail")


def send_support_reply(
    to_email: str, ticket_subject: str, reply_body: str, ticket_url: str = ""
) -> bool:
    """Отправляет пользователю ответ поддержки на e-mail."""
    if not smtp_configured():
        return False
    user = db.get_setting("smtp_user").strip()
    sender = db.get_setting("smtp_from").strip() or user
    sender = parseaddr(sender)[1] or sender
    brand = db.get_setting("brand_name", "3XUI Shop")
    subject = " ".join(str(ticket_subject or "Обращение").split())[:150]

    message = EmailMessage()
    message["Subject"] = f"Ответ поддержки: {subject} — {brand}"
    message["From"] = formataddr((brand, sender))
    message["To"] = to_email
    plain_body = (
        "Здравствуйте!\n\n"
        f"По вашему обращению «{subject}» поступил ответ поддержки:\n\n"
        f"{reply_body}\n\n"
        + (f"Открыть обращение: {ticket_url}\n\n" if ticket_url else "")
        + f"— {brand}\n"
    )
    message.set_content(plain_body)
    link_html = (
        f'<p style="margin:22px 0"><a href="{html.escape(ticket_url, quote=True)}" '
        'style="display:inline-block;background:#5b8cff;color:#fff;text-decoration:none;'
        'padding:12px 22px;border-radius:10px;font-weight:bold">Открыть обращение</a></p>'
        if ticket_url
        else ""
    )
    message.add_alternative(
        f"""<!doctype html>
<html lang="ru"><body style="margin:0;background:#070b14;font-family:Arial,sans-serif;color:#e8eefc">
  <div style="max-width:560px;margin:0 auto;padding:32px 20px">
    <div style="background:#0d1424;border:1px solid #1c2942;border-radius:16px;padding:28px">
      <h1 style="margin:0 0 12px;font-size:22px">{html.escape(brand)}</h1>
      <p style="color:#a9b6d3;line-height:1.6">По вашему обращению «{html.escape(subject)}» поступил ответ поддержки:</p>
      <div style="white-space:pre-wrap;color:#e8eefc;line-height:1.7;margin:18px 0">{html.escape(reply_body)}</div>
      {link_html}
    </div>
  </div>
</body></html>""",
        subtype="html",
    )
    return _send_message(message, "Не удалось отправить письмо с ответом поддержки")

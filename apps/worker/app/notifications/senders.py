# ruff: noqa: E501

"""Email transports that never expose addresses outside the worker process."""

from __future__ import annotations

import logging
import smtplib
import ssl
import threading
import uuid
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from typing import Protocol


class EmailSenderError(RuntimeError):
    """A sender failure with retry metadata for the queue consumer."""

    def __init__(self, code: str, *, retryable: bool) -> None:
        self.code = code
        self.retryable = retryable
        super().__init__(code)


@dataclass(frozen=True)
class OutboundEmail:
    delivery_id: str
    recipient: str
    subject: str
    text: str
    html: str
    sender: str
    reply_to: str
    list_id_header: str | None = None
    unsubscribe_url: str | None = None


class EmailSender(Protocol):
    def send(self, message: OutboundEmail) -> str: ...


class ConsoleEmailSender:
    """A local-only sender that records safe delivery metadata in logs."""

    def __init__(self, logger: logging.Logger) -> None:
        self.logger = logger

    def send(self, message: OutboundEmail) -> str:
        self.logger.info(
            "notification email accepted delivery_id=%s", message.delivery_id
        )
        return f"console-{uuid.uuid4().hex}"


class SmtpEmailSender:
    """A per-worker-thread SMTP connection using STARTTLS."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        timeout_seconds: float = 10,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.timeout_seconds = timeout_seconds
        self._connections = threading.local()

    def send(self, message: OutboundEmail) -> str:
        smtp = self._connection()
        email = _message(message)
        try:
            sender_address = parseaddr(message.sender)[1]
            if not sender_address:
                raise EmailSenderError("SMTP_SENDER_INVALID", retryable=False)
            code, response = smtp.mail(sender_address)
            if code >= 400:
                raise smtplib.SMTPResponseException(code, response)
            code, response = smtp.rcpt(message.recipient)
            if code >= 400:
                raise smtplib.SMTPResponseException(code, response)
            code, response = smtp.data(email.as_bytes())
        except smtplib.SMTPAuthenticationError as error:
            self._reset_connection()
            raise EmailSenderError(
                "SMTP_AUTHENTICATION_FAILED", retryable=True
            ) from error
        except smtplib.SMTPResponseException as error:
            self._reset_connection()
            raise EmailSenderError(
                f"SMTP_{error.smtp_code}", retryable=400 <= error.smtp_code < 500
            ) from error
        except (smtplib.SMTPException, OSError, TimeoutError) as error:
            self._reset_connection()
            raise EmailSenderError("SMTP_UNAVAILABLE", retryable=True) from error
        if 200 <= code < 300:
            return response.decode("utf-8", errors="replace")[:256]
        self._reset_connection()
        raise EmailSenderError(f"SMTP_{code}", retryable=400 <= code < 500)

    def _connection(self) -> smtplib.SMTP:
        existing = getattr(self._connections, "smtp", None)
        if existing is not None:
            return existing
        try:
            smtp = smtplib.SMTP(self.host, self.port, timeout=self.timeout_seconds)
            smtp.ehlo()
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
            if self.username:
                smtp.login(self.username, self.password)
        except (smtplib.SMTPException, OSError, TimeoutError) as error:
            raise EmailSenderError("SMTP_UNAVAILABLE", retryable=True) from error
        self._connections.smtp = smtp
        return smtp

    def _reset_connection(self) -> None:
        smtp = getattr(self._connections, "smtp", None)
        self._connections.smtp = None
        if smtp is not None:
            try:
                smtp.quit()
            except (smtplib.SMTPException, OSError):
                pass


def _message(outbound: OutboundEmail) -> EmailMessage:
    message = EmailMessage()
    message["Message-ID"] = make_msgid()
    message["Date"] = formatdate(localtime=False)
    message["From"] = outbound.sender
    message["To"] = outbound.recipient
    message["Subject"] = outbound.subject
    message["X-Stakes-Delivery-Id"] = outbound.delivery_id
    if outbound.reply_to:
        message["Reply-To"] = outbound.reply_to
    if outbound.list_id_header:
        message["List-Id"] = outbound.list_id_header
    if outbound.unsubscribe_url:
        message["List-Unsubscribe"] = f"<{outbound.unsubscribe_url}>"
        message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    message.set_content(outbound.text)
    message.add_alternative(outbound.html, subtype="html")
    return message

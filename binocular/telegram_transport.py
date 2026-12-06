"""Telegram Bot API transport with sanitized failure categories."""
from dataclasses import dataclass
from html import escape
import logging

import httpx


class _HideBotURL(logging.Filter):
    def filter(self, record):
        return "api.telegram.org/bot" not in record.getMessage()


@dataclass(frozen=True)
class TelegramError(Exception):
    message: str
    retry: bool = False
    retry_after: int = 0

    def __str__(self):
        return self.message


class TelegramTransport:
    def __init__(self, client):
        self.client = client
        logger = logging.getLogger("httpx")
        if not any(isinstance(item, _HideBotURL) for item in logger.filters):
            logger.addFilter(_HideBotURL())

    async def request(self, token, method, data):
        try:
            response = await self.client.post(f"https://api.telegram.org/bot{token}/{method}", json=data)
        except httpx.TimeoutException:
            raise TelegramError("Telegram request timed out", True) from None
        except httpx.HTTPError:
            raise TelegramError("Telegram connection failed", True) from None
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        status = payload.get("error_code", response.status_code)
        if response.status_code == 429 or status == 429:
            parameters = payload.get("parameters")
            hints = [response.headers.get("Retry-After", "")]
            if isinstance(parameters, dict):
                hints.append(str(parameters.get("retry_after", "")))
            delay = max((int(value) for value in hints if len(value) <= 9 and value.isascii()
                         and value.isdigit()), default=1)
            raise TelegramError("Telegram rate limit", True, delay)
        if response.is_success and payload.get("ok") is True and "result" in payload:
            return payload["result"]
        if status in (400, 403):
            raise TelegramError("Telegram rejected the request. Check the chat ID and bot permissions.")
        if status in (401, 404):
            raise TelegramError("Telegram rejected the bot token")
        if status == 409:
            raise TelegramError("Telegram updates are in use by a webhook or another client")
        raise TelegramError("Telegram service unavailable or invalid response", True)

    async def send(self, token, chat, text):
        payload = {"chat_id": int(chat), "text": text[:4000]}
        if " GOLD | " in text.partition("\n")[0] and len(text) <= 2500:
            lines = text.splitlines()
            rendered = [f"<b>{escape(lines[0])}</b>"]
            for line in lines[1:]:
                label, separator, value = line.partition(": ")
                rendered.append(f"{escape(label)}: <b>{escape(value)}</b>" if separator and value else escape(line))
            payload.update(text="\n".join(rendered), parse_mode="HTML")
        await self.request(token, "sendMessage", payload)

    async def send_html(self, token, chat, text):
        if len(text.encode("utf-16-le")) // 2 > 4000:
            raise TelegramError("Formatted Telegram message exceeds the delivery limit")
        await self.request(token, "sendMessage", {"chat_id": int(chat), "text": text, "parse_mode": "HTML"})

    async def updates(self, token, offset):
        result = await self.request(token, "getUpdates", {"offset": offset, "timeout": 0,
                                                         "allowed_updates": ["message"], "limit": 100})
        return result if isinstance(result, list) else []

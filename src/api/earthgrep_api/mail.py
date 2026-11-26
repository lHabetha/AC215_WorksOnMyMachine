"""Mail the API sends, through AWS SES (the App VM role may send as earthgrep.com): the forgot-password link and the
verify link after open sign-up."""

import asyncio
import html
from typing import Any, Protocol

from earthgrep_api.settings import ApiSettings

RESET_TEXT = """Someone asked to reset the password of your Earthgrep account.

Open this link within 2 hours to choose a new password:
{link}

If that wasn't you, ignore this mail. Your password stays the same.
"""

VERIFY_SUBJECT = "Confirm your Earthgrep email"
VERIFY_TEXT = """Welcome to Earthgrep.

Open this link to confirm your email and start searching:
{link}

The link works for 7 days. If you didn't make an Earthgrep account, ignore this mail.
"""
# Brand colours (ground #192129, green #34F56D). Inline styles only: mail clients drop <style> blocks.
VERIFY_HTML = """<!doctype html>
<html><body style="margin:0;padding:0;background:#192129;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#192129;">
<tr><td align="center" style="padding:40px 16px;font-family:Helvetica,Arial,sans-serif;color:#e8edf0;">
<table role="presentation" cellpadding="0" cellspacing="0" style="max-width:420px;width:100%;">
<tr><td style="font-size:22px;font-weight:bold;color:#34F56D;padding-bottom:24px;">Earthgrep</td></tr>
<tr><td style="font-size:16px;line-height:24px;padding-bottom:28px;">
Welcome. Confirm your email to start searching.</td></tr>
<tr><td style="padding-bottom:28px;">
<a href="{link}" style="display:inline-block;background:#34F56D;color:#192129;font-size:16px;font-weight:bold;
text-decoration:none;padding:14px 28px;border-radius:8px;">Confirm my email</a></td></tr>
<tr><td style="font-size:13px;line-height:20px;color:#9aa7b0;">
The link works for 7 days. If you didn't make an Earthgrep account, ignore this mail.</td></tr>
</table></td></tr></table>
</body></html>
"""


class Mailer(Protocol):
    async def send_reset(self, to: str, link: str) -> None: ...
    async def send_verify(self, to: str, link: str) -> None: ...


class SesMailer:
    def __init__(self, settings: ApiSettings) -> None:
        self.sender, self.region = settings.mail_from, settings.ses_region
        self._client: Any = None

    def _send(self, to: str, subject: str, text: str, html_body: str | None = None) -> None:
        import boto3

        if self._client is None:
            from botocore.config import Config

            # Short timeouts: the send runs after the answer, and a hung call would leave no log line at all.
            cfg = Config(connect_timeout=5, read_timeout=15, retries={"max_attempts": 3, "mode": "standard"})
            self._client = boto3.client("sesv2", region_name=self.region, config=cfg)
        body: dict[str, Any] = {"Text": {"Data": text}}
        if html_body is not None:
            body["Html"] = {"Data": html_body}
        self._client.send_email(
            FromEmailAddress=self.sender,
            Destination={"ToAddresses": [to]},
            Content={"Simple": {"Subject": {"Data": subject}, "Body": body}},
        )

    async def send_reset(self, to: str, link: str) -> None:
        await asyncio.to_thread(self._send, to, "Reset your Earthgrep password", RESET_TEXT.format(link=link))

    async def send_verify(self, to: str, link: str) -> None:
        page = VERIFY_HTML.format(link=html.escape(link, quote=True))
        await asyncio.to_thread(self._send, to, VERIFY_SUBJECT, VERIFY_TEXT.format(link=link), page)

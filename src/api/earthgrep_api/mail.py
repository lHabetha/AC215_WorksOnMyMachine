"""Mail the API sends: only the forgot-password link, through AWS SES (the App VM role may send as earthgrep.com)."""

import asyncio
from typing import Any, Protocol

from earthgrep_api.settings import ApiSettings

RESET_TEXT = """Someone asked to reset the password of your Earthgrep account.

Open this link within 2 hours to choose a new password:
{link}

If that wasn't you, ignore this mail. Your password stays the same.
"""


class Mailer(Protocol):
    async def send_reset(self, to: str, link: str) -> None: ...


class SesMailer:
    def __init__(self, settings: ApiSettings) -> None:
        self.sender, self.region = settings.mail_from, settings.ses_region
        self._client: Any = None

    def _send(self, to: str, link: str) -> None:
        import boto3

        if self._client is None:
            from botocore.config import Config

            # Short timeouts: the send runs after the answer, and a hung call would leave no log line at all.
            cfg = Config(connect_timeout=5, read_timeout=15, retries={"max_attempts": 3, "mode": "standard"})
            self._client = boto3.client("sesv2", region_name=self.region, config=cfg)
        self._client.send_email(
            FromEmailAddress=self.sender,
            Destination={"ToAddresses": [to]},
            Content={
                "Simple": {
                    "Subject": {"Data": "Reset your Earthgrep password"},
                    "Body": {"Text": {"Data": RESET_TEXT.format(link=link)}},
                }
            },
        )

    async def send_reset(self, to: str, link: str) -> None:
        await asyncio.to_thread(self._send, to, link)

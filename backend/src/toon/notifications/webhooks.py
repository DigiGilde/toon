"""A Mattermost incoming webhook: which URLs Toon accepts, and the one way it
posts to one.

The URL is a secret: whoever has it posts in the channel. It is checked when
an admin saves it and again before every post, since the operator can take a
host off the list in between. The server posts only to a host the operator
listed in TOON_FEEDBACK_WEBHOOK_HOSTS, matched exactly with its port and its
path if it has one, and there only to the path of an incoming webhook, over
https, without following a redirect, without a proxy from the environment,
with short timeouts and a deadline, and without reading the answer.
"""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from urllib.parse import urlsplit

import httpx

from toon.config import HTTPS_PORT, WebhookServer, is_ip_literal
from toon.models.notifications import WEBHOOK_URL_MAX

TIMEOUT = httpx.Timeout(5.0, connect=3.0)
# TIMEOUT holds per read, so a server that keeps saying something could keep
# a post open for as long as it likes. This is for the whole exchange.
POST_DEADLINE_S = 10.0

# The name above a post, where the Mattermost server lets a webhook choose one
# (EnablePostUsernameOverride). Elsewhere it ignores this and shows its own.
SENDER = "Toon"

_HOOK_ID = re.compile(r"[\w-]+", re.ASCII)

# httpx logs the URL of every request at INFO, and this one is a secret.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

# A 4xx is about the webhook, except these two, which pass.
_REFUSED = frozenset(range(400, 500)) - {408, 429}

# The problem+json keys of a refused URL (toon/messages.py).
KEY_LENGTH = "WEBHOOK_URL_INVALID.length"
KEY_FORM = "WEBHOOK_URL_INVALID.form"
KEY_SCHEME = "WEBHOOK_URL_INVALID.scheme"
KEY_CREDENTIALS = "WEBHOOK_URL_INVALID.credentials"
KEY_IP_LITERAL = "WEBHOOK_URL_INVALID.ip_literal"
KEY_PORT = "WEBHOOK_URL_INVALID.port"
KEY_HOST_NOT_ALLOWED = "WEBHOOK_HOST_NOT_ALLOWED"


class WebhookUrlError(ValueError):
    """A URL Toon will not post to. `key` is the problem+json message key."""

    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__(key)


class WebhookDeliveryError(Exception):
    """A post that did not get a 2xx. Its text never holds the URL. `refused`
    is whether Mattermost itself turned it down, as it does for a webhook or a
    channel that is gone: trying again does not help."""

    def __init__(self, reason: str, *, refused: bool = False) -> None:
        self.refused = refused
        super().__init__(reason)


def _server_path(path: str) -> str | None:
    """The path of the server in the one Mattermost gives an incoming webhook:
    `/chat` in `/chat/hooks/abc`, or None when `path` is no such path."""
    server, hooks, hook_id = path.rpartition("/hooks/")
    return server if hooks and _HOOK_ID.fullmatch(hook_id) else None


def check_url(url: str, allowed: frozenset[WebhookServer]) -> WebhookServer:
    """The listed server that `url` is a webhook of, or a WebhookUrlError naming why not.

    In order: the form (length, whitespace, control or non-ASCII characters,
    something urlsplit cannot read), https, no credentials, no IP address,
    the list, the path of an incoming webhook, then the path of the server
    when the list names one. A host on the list with another port is a refusal
    of the port, so an admin learns what to change."""
    if len(url) > WEBHOOK_URL_MAX:
        raise WebhookUrlError(KEY_LENGTH)
    if not url.isascii() or any(char.isspace() or unicodedata.category(char)[0] == "C" for char in url):
        raise WebhookUrlError(KEY_FORM)
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise WebhookUrlError(KEY_FORM) from None
    if parts.scheme.lower() != "https":
        raise WebhookUrlError(KEY_SCHEME)
    if "@" in parts.netloc:
        raise WebhookUrlError(KEY_CREDENTIALS)
    host = (parts.hostname or "").lower()
    if not host or parts.fragment or "\\" in url:
        raise WebhookUrlError(KEY_FORM)
    if is_ip_literal(host) or parts.netloc.startswith("["):
        raise WebhookUrlError(KEY_IP_LITERAL)
    port = HTTPS_PORT if port is None else port
    listed = [server for server in allowed if server.host == host]
    by_path = {server.path: server for server in listed if server.port == port}
    if by_path:
        path = _server_path(parts.path)
        if parts.query or path is None:
            raise WebhookUrlError(KEY_FORM)
        server = by_path.get(path) or by_path.get("")
        if server:
            return server
    elif listed:
        raise WebhookUrlError(KEY_PORT)
    raise WebhookUrlError(KEY_HOST_NOT_ALLOWED)


def make_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """The client every post goes through. `transport` is for tests only."""
    return httpx.AsyncClient(
        follow_redirects=False,
        trust_env=False,
        timeout=TIMEOUT,
        headers={"User-Agent": "Toon"},
        transport=transport,
    )


async def post(client: httpx.AsyncClient, url: str, text: str) -> None:
    """Posts `text` to the webhook. Anything but a 2xx, a redirect included,
    is a WebhookDeliveryError; the body of the answer is never read."""
    try:
        async with (
            asyncio.timeout(POST_DEADLINE_S),
            client.stream("POST", url, json={"text": text, "username": SENDER}) as response,
        ):
            status = response.status_code
    except Exception as error:
        # Every exception: httpx reads the Location of a redirect it does not
        # follow, and one it cannot parse raises outside httpx.HTTPError. The
        # class only: a message can hold the URL.
        raise WebhookDeliveryError(type(error).__name__) from None
    if not 200 <= status < 300:
        raise WebhookDeliveryError(f"HTTP {status}", refused=status in _REFUSED)

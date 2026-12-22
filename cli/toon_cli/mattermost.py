"""toon site mattermost: where Toon posts the new feedback of a site, and
setting that channel with your own Mattermost token.

The token goes to the Mattermost server and nowhere else: Toon only gets the
address of the webhook. Neither of the two is ever printed or stored here."""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
import urllib.parse
import warnings
from typing import NamedTuple

import httpx

from toon_cli.common import UsageError, _split_site
from toon_cli.hosts import _LOOPBACK_RE, _setup
from toon_cli.output import _clean, _print_problem_detail
from toon_cli.session import _get_member_token
from toon_cli.transport import RETRY_ANY_TRANSPORT, _problem_data, _request

TOKEN_VARIABLE = "MATTERMOST_TOKEN"
LANGUAGES = {"nl": "Dutch", "en": "English"}
WEBHOOK_NAME = "Toon feedback"
WEBHOOK_LIST = "Integrations > Incoming Webhooks"
MAX_DESCRIPTION_LENGTH = 500
NO_HOSTS = (
    "This Toon posts to no Mattermost server: its operator has to list one in TOON_FEEDBACK_WEBHOOK_HOSTS first."
)

CHANNEL_PATH_RE = re.compile(
    r"(?P<base>(?:/[A-Za-z0-9_-]+)*)/(?P<team>[A-Za-z0-9-]{1,64})/channels/(?P<channel>[A-Za-z0-9_-]{1,64})/?"
)
CHANNEL_LINK_FORM = "https://<server>/<team>/channels/<channel>, as 'Copy link' on the channel gives it"
MATTERMOST_ID_RE = re.compile(r"[a-z0-9]{26}")
TOKEN_RE = re.compile(r"[!-~]+")


class ChannelLink(NamedTuple):
    server: str
    host: str
    # The path Mattermost runs under, such as /chat, or empty.
    base: str
    team: str
    channel: str


def _parse_channel_link(link: str) -> ChannelLink:
    """The parts of a channel link. A refusal never quotes the link, which can
    carry a password."""
    refusal = UsageError(f"The channel link must look like {CHANNEL_LINK_FORM}")
    link = link.strip()
    try:
        parts = urllib.parse.urlsplit(link)
        port = parts.port
        httpx.URL(link)
    except (httpx.InvalidURL, ValueError):
        raise refusal from None
    match = CHANNEL_PATH_RE.fullmatch(parts.path)
    if parts.scheme not in ("https", "http") or not parts.hostname or "@" in parts.netloc or match is None:
        raise refusal
    if parts.scheme == "http" and not _LOOPBACK_RE.match(link):
        raise UsageError("Use an https:// channel link: your Mattermost token goes to that server")
    host = parts.hostname if port in (None, 443) else f"{parts.hostname}:{port}"
    return ChannelLink(
        server=f"{parts.scheme}://{parts.netloc}{match['base']}",
        host=host,
        base=match["base"],
        team=match["team"].lower(),
        channel=match["channel"].lower(),
    )


def _text(data: dict, key: str) -> str | None:
    value = data.get(key)
    return _clean(value, 255) if isinstance(value, str) and value else None


def _language(data: dict, key: str = "language") -> str:
    code = data.get(key)
    return f", in {LANGUAGES[code]}" if isinstance(code, str) and code in LANGUAGES else ""


def _webhook_status(host: str, group: str, site: str) -> dict | None:
    """Where the site posts now, or None after an error has been printed."""
    response = _request(
        host,
        "GET",
        f"{host}/-/api/v1/sites/{group}/{site}/feedback-webhook",
        headers={"Authorization": f"Bearer {_get_member_token(host)}"},
        timeout=30.0,
        retry_on=RETRY_ANY_TRANSPORT,
    )
    if response is None:
        return None
    if response.status_code != 200:
        _print_problem_detail(response)
        return None
    return _problem_data(response)


def _allowed_hosts(status: dict) -> list[str]:
    hosts = status.get("allowedHosts")
    return [_clean(host, 255) for host in hosts if isinstance(host, str)] if isinstance(hosts, list) else []


def _may_post_to(link: ChannelLink, allowed: list[str]) -> bool:
    """Whether the operator lists this server: its host with any path, or its
    host with exactly this one. The token goes there, so another service on
    the same host is not enough."""
    return link.host in allowed or f"{link.host}{link.base}" in allowed


def _print_status(where: str, status: dict, allowed: list[str]) -> None:
    own, group_host = _text(status, "host"), _text(status, "groupHost")
    if own is not None:
        since = _text(status, "setAt")
        print(
            f"{where} posts new feedback to its own Mattermost channel on {own}{_language(status)}"
            + (f", set at {since}." if since else ".")
        )
    elif group_host is not None:
        print(f"{where} has no channel of its own: new feedback goes to the one of its group, on {group_host}{_language(status, 'groupLanguage')}.")
    else:
        print(f"{where} posts new feedback to no Mattermost channel.")
    if not allowed:
        print(NO_HOSTS)
        return
    print(f"This Toon may post to: {', '.join(allowed)}")
    replace = " --replace" if own is not None else ""
    print(f"Set a channel with: toon site mattermost {where} <channel link>{replace}")


def _mattermost_token(link: ChannelLink) -> str:
    """Your own token, from MATTERMOST_TOKEN or a hidden prompt. Never an
    argument: that ends up in the shell history and the process list."""
    token = os.environ.get(TOKEN_VARIABLE, "").strip()
    if token:
        source = f"The token in {TOKEN_VARIABLE}"
    else:
        source = "The Mattermost token"
        # Not left to getpass: without a terminal on stdin it may still find
        # one in /dev/tty, and wait there for someone who is not looking.
        if sys.stdin is None or not sys.stdin.isatty():
            raise UsageError(
                "This needs your Mattermost token, and there is no terminal here to type it in. Run the command "
                f"in a terminal of your own, or set {TOKEN_VARIABLE} in a script. Do not paste the token in a chat."
            )
        try:
            with warnings.catch_warnings():
                # getpass goes on in the clear, with a warning, where it cannot hide the input.
                warnings.simplefilter("error", getpass.GetPassWarning)
                token = getpass.getpass(f"Mattermost token for {link.host} (hidden, not stored): ").strip()
        except getpass.GetPassWarning:
            raise UsageError(
                f"This terminal cannot hide what you type: set {TOKEN_VARIABLE} instead"
            ) from None
        except (EOFError, KeyboardInterrupt):
            print(file=sys.stderr)
            token = ""
        if not token:
            raise UsageError("No Mattermost token given, nothing changed")
    if not TOKEN_RE.fullmatch(token):
        raise UsageError(f"{source} is not a token: it holds a space or another character a token never has")
    return token


REFUSALS = {
    401: "Mattermost does not accept this token: it is wrong, revoked or expired.",
    403: "Your Mattermost account may not do this. Making a webhook takes the right to manage incoming webhooks "
    "in that team, which by default only team and system admins have.",
    404: "Mattermost knows no such team or channel, or your account is not in it. Check the channel link.",
    501: "Incoming webhooks are turned off on this Mattermost server. A system admin can turn them on.",
}


def _mattermost(
    link: ChannelLink, token: str, method: str, path: str, expected: int, body: dict | None = None
) -> dict | None:
    """One call to the Mattermost API; None after an error has been printed."""
    response = _request(
        link.host,
        method,
        f"{link.server}/api/v4{path}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30.0,
        **({} if body is None else {"json": body}),
    )
    if response is None:
        return None
    data = _problem_data(response)
    if response.status_code == expected:
        return data
    print(f"Error: {REFUSALS.get(response.status_code, 'Mattermost gave an unexpected answer.')}", file=sys.stderr)
    said = _text(data, "message")
    print(f"HTTP {response.status_code} from {link.host}" + (f": {said}" if said else ""), file=sys.stderr)
    return None


def _mattermost_id(link: ChannelLink, data: dict) -> str | None:
    value = data.get("id")
    if isinstance(value, str) and MATTERMOST_ID_RE.fullmatch(value):
        return value
    print(
        f"Error: unexpected answer from {link.host}. Is this the address of Mattermost itself, "
        "without a sign-in page in front of it?",
        file=sys.stderr,
    )
    return None


def _remove_webhook(link: ChannelLink, token: str, webhook_id: str) -> None:
    if _mattermost(link, token, "DELETE", f"/hooks/incoming/{webhook_id}", 200) is not None:
        print("The webhook just made in Mattermost has been removed again.", file=sys.stderr)
        return
    print(
        f"The webhook just made is still in Mattermost: remove '{WEBHOOK_NAME}' there under {WEBHOOK_LIST}.",
        file=sys.stderr,
    )


def cmd_site_mattermost(args: argparse.Namespace) -> int:
    host = _setup(args)
    group, site = _split_site(args.site, "The site")
    where = f"{group}/{site}"
    if args.channel is None:
        if args.language or args.replace:
            raise UsageError("--language and --replace go with a channel link")
        status = _webhook_status(host, group, site)
        if status is None:
            return 1
        _print_status(where, status, _allowed_hosts(status))
        return 0
    link = _parse_channel_link(args.channel)

    # Toon first: whoever may not set this, or names another server than the
    # operator allows, is stopped before a token is asked for or sent.
    status = _webhook_status(host, group, site)
    if status is None:
        return 1
    allowed = _allowed_hosts(status)
    if not allowed:
        print(f"Error: {NO_HOSTS}", file=sys.stderr)
        return 1
    if not _may_post_to(link, allowed):
        print(f"Error: this Toon does not post to {link.host}{link.base}, only to: {', '.join(allowed)}", file=sys.stderr)
        return 1
    previous = _text(status, "host")
    if previous is not None and not args.replace:
        print(
            f"Error: {where} already posts to a channel on {previous}. Pass --replace to post to this one instead.",
            file=sys.stderr,
        )
        return 1

    token = _mattermost_token(link)
    channel = _mattermost(link, token, "GET", f"/teams/name/{link.team}/channels/name/{link.channel}", 200)
    channel_id = _mattermost_id(link, channel) if channel is not None else None
    if channel_id is None:
        return 1
    # Again, since the prompt can outlast it, and before the webhook exists.
    toon_token = _get_member_token(host)
    webhook = _mattermost(
        link,
        token,
        "POST",
        "/hooks/incoming",
        201,
        {
            "channel_id": channel_id,
            "display_name": WEBHOOK_NAME,
            "description": f"New feedback on {host}/{where}"[:MAX_DESCRIPTION_LENGTH],
            "channel_locked": True,
        },
    )
    webhook_id = _mattermost_id(link, webhook) if webhook is not None else None
    if webhook_id is None:
        return 1

    body = {"url": f"{link.server}/hooks/{webhook_id}"}
    if args.language:
        body["language"] = args.language
    response = _request(
        host,
        "PUT",
        f"{host}/-/api/v1/sites/{where}/feedback-webhook",
        headers={"Authorization": f"Bearer {toon_token}"},
        json=body,
        timeout=30.0,
        retry_on=RETRY_ANY_TRANSPORT,
    )
    if response is None or response.status_code >= 500:
        if response is not None:
            _print_problem_detail(response)
        print(
            f"Toon may or may not have stored the channel: check with 'toon site mattermost {where}'. If it did not, "
            f"remove '{WEBHOOK_NAME}' in Mattermost under {WEBHOOK_LIST} and run this again.",
            file=sys.stderr,
        )
        return 1
    if response.status_code != 200:
        _print_problem_detail(response)
        _remove_webhook(link, token, webhook_id)
        return 1

    name = _text(channel, "display_name") or link.channel
    print(f"New feedback on {where} is now posted in '{name}' on {link.host}{_language(_problem_data(response))}.")
    print("A post holds the page, the kind of feedback and a link to Toon, not the text or who sent it.")
    if previous is not None:
        print(f"The webhook it replaces still exists on {previous}: remove it there under {WEBHOOK_LIST}.")
    print(f"Change or remove it: {host}/{where}/feedback")
    return 0

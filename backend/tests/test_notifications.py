"""Notifications of new feedback without a database (docs/design.md §16.16):
the words in both languages, the email, the Mattermost post, the webhook
URL guard, the one way Toon posts, and SMTP.

Special characters are written as chr() so this file holds none of them
itself.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import smtplib
import ssl
import uuid
from datetime import UTC, datetime
from email import message_from_bytes
from email.policy import default as default_policy
from string import Formatter

import httpx
import pytest

from toon.config import Settings, WebhookServer
from toon.notifications import mattermost, texts, webhooks
from toon.notifications.content import MAX_LISTED_ITEMS, MAX_PAGE_SHOWN, MAX_TITLE_SHOWN, Batch, Item
from toon.notifications.mail import SMTP_TIMEOUT_S, SmtpMailer, build_email
from toon.notifications.webhooks import (
    TIMEOUT,
    WebhookDeliveryError,
    WebhookUrlError,
    check_url,
    make_client,
    post,
)

ADMIN = "https://beheer.toon.example"
ALLOWED = frozenset({WebhookServer("mattermost.example.org", 443), WebhookServer("chat.example.org", 8443)})
HOOK = "https://mattermost.example.org/hooks/xn1x3s7n6pnqbbz8m9zjqsn5rw"
NOW = datetime(2026, 11, 21, 13, 3, tzinfo=UTC)
ELLIPSIS = chr(0x2026)


def _item(**values) -> Item:
    fields = {
        "id": uuid.UUID("11111111-2222-3333-4444-555555555555"),
        "kind": "point",
        "target": "live",
        "preview_ref": None,
        "page_path": "docs/intro.html",
        "created_at": NOW,
        "has_screenshot": False,
        **values,
    }
    return Item(**fields)


def _batch(*items: Item) -> Batch:
    return Batch(admin_base=ADMIN, group="aurora", site="docs", title="Aurora docs", items=items or (_item(),))


def _settings(**values) -> Settings:
    return Settings(
        db_url="postgresql+asyncpg://toon@localhost/toon",
        content_root="/tmp/toon-content",  # noqa: S108 - never touched here
        oidc_issuer="https://idp.example",
        oidc_client_id="toon",
        oidc_client_private_jwk="{}",
        session_secret="sessie-geheim-van-minstens-32-bytes!",
        audit_pepper="audit-pepper-van-minstens-32-bytes!!",
        audit_ip_key="a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=",
        content_base_url="https://toon.example",
        base_url=ADMIN,
        environment="dev",
        **values,
    )


# -- The words --------------------------------------------------------------


def test_both_languages_hold_the_same_keys_and_placeholders() -> None:
    assert set(texts.NL) == set(texts.EN)
    for key, dutch in texts.NL.items():
        fields = {name for _, name, _, _ in Formatter().parse(dutch) if name}
        assert fields == {name for _, name, _, _ in Formatter().parse(texts.EN[key]) if name}, key
        assert dutch.strip() and texts.EN[key].strip(), key


def test_a_member_without_a_language_reads_dutch() -> None:
    assert texts.language(None) == "nl"
    assert texts.language("") == "nl"
    assert texts.language("fr") == "nl"
    assert texts.language("en") == "en"


def test_time_is_amsterdam_time_written_per_language() -> None:
    assert texts.when("nl", NOW) == "21-11-2026 om 14:03 (Nederlandse tijd)"
    assert texts.when("en", NOW) == "2026-11-21 at 14:03 (Amsterdam time)"
    summer = datetime(2026, 7, 1, 10, 0, tzinfo=UTC)
    assert texts.when("en", summer) == "2026-07-01 at 12:00 (Amsterdam time)"


# -- The email --------------------------------------------------------------


def _email(batch: Batch, lang: str = "en"):
    message = build_email(batch, lang=lang, to="lid@example.nl", sender="noreply@example.org", now=NOW)
    return message_from_bytes(message.as_bytes(), policy=default_policy)


def _body(parsed) -> str:
    return parsed.get_content().replace("\r\n", "\n")


def test_the_email_names_metadata_and_links_to_each_item() -> None:
    preview = _item(
        id=uuid.UUID("99999999-2222-3333-4444-555555555555"),
        kind="area",
        target="preview",
        preview_ref="pr-12",
        page_path="",
        has_screenshot=True,
    )
    parsed = _email(_batch(_item(), preview))
    body = _body(parsed)
    assert parsed["Subject"] == "2 new feedback items on Aurora docs"
    assert parsed["To"] == "lid@example.nl"
    assert parsed["From"] == "noreply@example.org"
    assert parsed["Auto-Submitted"] == "auto-generated"
    assert parsed["List-Unsubscribe"] == f"<{ADMIN}/aurora/docs/feedback>"
    assert parsed["Content-Language"] == "en"
    assert parsed["Message-ID"].endswith("@example.org>")
    assert parsed.get_content_type() == "text/plain"
    assert "There are 2 new feedback items on Aurora docs (aurora/docs):" in body
    assert "1. Point on /docs/intro.html, the live site, 2026-11-21 at 14:03 (Amsterdam time)" in body
    assert f"   {ADMIN}/aurora/docs/feedback/11111111-2222-3333-4444-555555555555" in body
    assert "2. Area on the home page, preview pr-12, 2026-11-21 at 14:03 (Amsterdam time), with screenshot" in body
    assert f"{ADMIN}/-/profile" in body


def test_one_item_reads_as_one_in_dutch() -> None:
    parsed = _email(_batch(_item(kind="page")), lang="nl")
    body = _body(parsed)
    assert parsed["Subject"] == "Nieuwe feedback op Aurora docs"
    assert "Er is nieuwe feedback op Aurora docs (aurora/docs):" in body
    assert "1. Hele pagina op /docs/intro.html, de live site, 21-11-2026 om 14:03 (Nederlandse tijd)" in body
    assert "tabblad Feedback" in body


def test_the_email_lists_twenty_items_and_counts_the_rest() -> None:
    items = tuple(_item(id=uuid.uuid4()) for _ in range(MAX_LISTED_ITEMS + 3))
    parsed = _email(_batch(*items))
    body = _body(parsed)
    assert parsed["Subject"] == f"{MAX_LISTED_ITEMS + 3} new feedback items on Aurora docs"
    assert f"{MAX_LISTED_ITEMS}. Point" in body
    assert f"{MAX_LISTED_ITEMS + 1}. Point" not in body
    assert f"And 3 more on the Feedback tab:\n{ADMIN}/aurora/docs/feedback" in body


def test_the_longest_address_stays_whole_in_the_header() -> None:
    """Past 78 characters the default policy writes the header as an encoded
    word, which no mail client reads as an address."""
    slug = "a" * 63
    to = f"{'b' * 64}@{'c' * 60}.example.nl"
    batch = Batch(admin_base=ADMIN, group=slug, site=slug, title="Docs", items=(_item(),))
    raw = build_email(batch, lang="nl", to=to, sender="noreply@example.org", now=NOW).as_bytes()
    assert f"List-Unsubscribe: <{ADMIN}/{slug}/{slug}/feedback>\r\n".encode() in raw
    assert f"To: {to}\r\n".encode() in raw
    body = raw.partition(b"\r\n\r\n")[2]
    assert max(len(line) for line in body.split(b"\r\n")) <= 78


@pytest.mark.parametrize(
    ("title", "shown"),
    [
        ("Docs\r\nBcc: x@evil.test", "Docs Bcc: x@evil.test"),
        (f"Co{chr(0xF6)}rdinatie en financi{chr(0xEB)}n", f"Co{chr(0xF6)}rdinatie en financi{chr(0xEB)}n"),
        ("t" * 500, "t" * (MAX_TITLE_SHOWN - 1) + ELLIPSIS),
        (chr(0xEB) * 500, chr(0xEB) * (MAX_TITLE_SHOWN - 1) + ELLIPSIS),
    ],
    ids=["line-break", "accents", "long", "long-with-accents"],
)
def test_a_title_stays_one_readable_subject(title: str, shown: str) -> None:
    batch = dataclasses.replace(_batch(), title=title)
    raw = build_email(batch, lang="nl", to="lid@example.nl", sender="noreply@example.org", now=NOW).as_bytes()
    parsed = message_from_bytes(raw, policy=default_policy)
    assert parsed["Subject"] == f"Nieuwe feedback op {shown}"
    assert parsed["Bcc"] is None
    assert f"op {shown} (aurora/docs):" in _body(parsed)
    # RFC 2047: no encoded word over 75 characters.
    headers = raw.partition(b"\r\n\r\n")[0]
    assert max(map(len, headers.split(b"\r\n"))) <= 78


def test_a_long_page_path_is_cut() -> None:
    body = _body(_email(_batch(_item(page_path="a" * 500))))
    assert "/" + "a" * (MAX_PAGE_SHOWN - 2) + ELLIPSIS in body
    assert "a" * MAX_PAGE_SHOWN not in body


def test_an_address_that_would_add_a_header_is_refused() -> None:
    with pytest.raises(ValueError):
        build_email(_batch(), lang="en", to="lid@example.nl\r\nBcc: x@evil.test", sender="noreply@example.org", now=NOW)


# -- The Mattermost post ----------------------------------------------------


ITEM_URL = f"{ADMIN}/aurora/docs/feedback/11111111-2222-3333-4444-555555555555"


def test_the_post_has_a_line_and_a_link_per_item() -> None:
    items = (_item(), _item(kind="page", page_path="", target="preview", preview_ref="pr-42"))
    assert mattermost.build_post(_batch(*items), "nl") == (
        "2 nieuwe feedbackpunten op Aurora docs\n"
        "\n"
        f"- Punt op `/docs/intro.html`, de live site. [Openen in Toon]({ITEM_URL})\n"
        f"- Hele pagina op de startpagina, preview pr-42. [Openen in Toon]({ITEM_URL})"
    )


def test_the_post_about_one_item_is_in_the_language_of_the_webhook() -> None:
    assert mattermost.build_post(_batch(_item()), "en") == (
        "New feedback on Aurora docs\n"
        "\n"
        f"- Point on `/docs/intro.html`, the live site. [Open in Toon]({ITEM_URL})"
    )


def test_a_post_lists_so_many_items_and_links_to_the_tab_for_the_rest() -> None:
    items = tuple(_item(id=uuid.uuid4(), page_path="`" * 500) for _ in range(MAX_LISTED_ITEMS + 5))
    post = mattermost.build_post(_batch(*items), "nl")
    assert post.count("\n- ") == MAX_LISTED_ITEMS
    assert post.endswith(f"\n\nEn nog 5 op het tabblad Feedback: [Openen in Toon]({ADMIN}/aurora/docs/feedback)")
    # What Mattermost takes in one post (model.PostMessageMaxRunesV2).
    assert len(post) <= 16383


def test_a_page_stays_inside_its_inline_code() -> None:
    """The page path comes from the visitor's browser. In inline code Mattermost
    reads no mention, link or formatting, so a path must not end it, nor hold
    Slack's `<!channel>`, which Mattermost replaces everywhere."""
    hostile = "@all/`x`/<!channel>\n# [x](https://evil.test)" + chr(0x202E)
    post = mattermost.build_post(_batch(_item(page_path=hostile)), "en")
    line = post.split("\n")[2]
    assert line == (
        "- Point on `/%40all/%60x%60/%3C!channel%3E%0A# [x](https://evil.test)%E2%80%AE`, the live site. "
        f"[Open in Toon]({ITEM_URL})"
    )
    assert len(post.split("\n")) == 3


def test_a_title_neither_formats_the_post_nor_calls_anyone() -> None:
    joiner = chr(0x2060)
    title = "@channel <!here> <//evil.test|x> [x](//evil.test) *b* :smile: #tag ~town a&b" + chr(0x202E)
    batch = dataclasses.replace(_batch(_item()), title=title)
    assert mattermost.build_post(batch, "en").split("\n")[0] == (
        f"New feedback on @{joiner}channel &lt;!here> &lt;//evil\\.test|x> \\[x\\](//evil\\.test) "
        f"\\*b\\* :{joiner}smile:{joiner} #{joiner}tag \\~{joiner}town a&amp;b"
    )


# -- The webhook URL --------------------------------------------------------


def test_a_test_message_names_the_site_or_the_group() -> None:
    assert mattermost.build_test_post("nl", site="Jaarverslag 2025") == (
        "Dit is een testbericht van Toon. Hier komen meldingen over nieuwe feedback op Jaarverslag 2025."
    )
    assert mattermost.build_test_post("en", group="Team") == (
        "This is a test message from Toon. Notifications of new feedback on the sites of Team will appear here."
    )


def test_a_name_in_a_test_message_neither_formats_it_nor_calls_anyone() -> None:
    hostile = "@all <!channel> [x](https://evil.test)"
    for post_text in (mattermost.build_test_post("nl", site=hostile), mattermost.build_test_post("nl", group=hostile)):
        assert "@all" not in post_text
        assert "<!channel>" not in post_text
        assert "[x]" not in post_text


def test_an_allowed_url_gives_its_host_and_port() -> None:
    target = check_url(HOOK, ALLOWED)
    assert (target.host, target.port) == ("mattermost.example.org", 443)
    target = check_url("HTTPS://Chat.Example.org:8443/hooks/abc", ALLOWED)
    assert (target.host, target.port) == ("chat.example.org", 8443)
    assert check_url("https://mattermost.example.org:443/hooks/abc", ALLOWED).port == 443


def test_a_mattermost_below_a_path_is_allowed() -> None:
    target = check_url("https://mattermost.example.org/chat/hooks/xn1x3s7n6pnqbbz8m9zjqsn5rw", ALLOWED)
    assert (target.host, target.port) == ("mattermost.example.org", 443)


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("http://mattermost.example.org/hooks/abc", "WEBHOOK_URL_INVALID.scheme"),
        ("ftp://mattermost.example.org/hooks/abc", "WEBHOOK_URL_INVALID.scheme"),
        ("mattermost.example.org/hooks/abc", "WEBHOOK_URL_INVALID.scheme"),
        ("https://user:pw@mattermost.example.org/hooks/abc", "WEBHOOK_URL_INVALID.credentials"),
        ("https://user@mattermost.example.org/hooks/abc", "WEBHOOK_URL_INVALID.credentials"),
        ("https://evil.test@mattermost.example.org/hooks/abc", "WEBHOOK_URL_INVALID.credentials"),
        ("https://127.0.0.1/hooks/abc", "WEBHOOK_URL_INVALID.ip_literal"),
        ("https://10.0.0.5:443/hooks/abc", "WEBHOOK_URL_INVALID.ip_literal"),
        ("https://[::1]/hooks/abc", "WEBHOOK_URL_INVALID.ip_literal"),
        ("https://[fd00::1]:8443/hooks/abc", "WEBHOOK_URL_INVALID.ip_literal"),
        ("https://2130706433/hooks/abc", "WEBHOOK_URL_INVALID.ip_literal"),
        ("https://0x7f.1/hooks/abc", "WEBHOOK_URL_INVALID.ip_literal"),
        ("https://mattermost.example.org:8443/hooks/abc", "WEBHOOK_URL_INVALID.port"),
        ("https://chat.example.org/hooks/abc", "WEBHOOK_URL_INVALID.port"),
        ("https://mattermost.example.org:0/hooks/abc", "WEBHOOK_URL_INVALID.port"),
        ("https://mattermost.example.org:99999/hooks/abc", "WEBHOOK_URL_INVALID.form"),
        ("https://mattermost.example.org:abc/hooks/abc", "WEBHOOK_URL_INVALID.form"),
        ("https://evil.test/hooks/abc", "WEBHOOK_HOST_NOT_ALLOWED"),
        ("https://mattermost.example.org.evil.test/hooks/abc", "WEBHOOK_HOST_NOT_ALLOWED"),
        ("https://mattermost.example.org./hooks/abc", "WEBHOOK_HOST_NOT_ALLOWED"),
        ("https://xmattermost.example.org/hooks/abc", "WEBHOOK_HOST_NOT_ALLOWED"),
        ("https://matter%6dost.example.org/hooks/abc", "WEBHOOK_HOST_NOT_ALLOWED"),
        ("https://mattermost.example.org/hooks/abc#x", "WEBHOOK_URL_INVALID.form"),
        ("https://mattermost.example.org\\@evil.test/hooks", "WEBHOOK_URL_INVALID.credentials"),
        ("https://mattermost.example.org\\hooks", "WEBHOOK_URL_INVALID.form"),
        ("https:///hooks/abc", "WEBHOOK_URL_INVALID.form"),
        ("https://mattermost.example.org", "WEBHOOK_URL_INVALID.form"),
        ("https://mattermost.example.org/chat", "WEBHOOK_URL_INVALID.form"),
        ("https://mattermost.example.org/hooks/", "WEBHOOK_URL_INVALID.form"),
        ("https://mattermost.example.org/hooks/abc/../../api", "WEBHOOK_URL_INVALID.form"),
        ("https://mattermost.example.org/hooks/%2e%2e", "WEBHOOK_URL_INVALID.form"),
        ("https://mattermost.example.org/hooks/abc?x=1", "WEBHOOK_URL_INVALID.form"),
        ("https://mattermost.example.org/hooks/ abc", "WEBHOOK_URL_INVALID.form"),
        (" https://mattermost.example.org/hooks/abc", "WEBHOOK_URL_INVALID.form"),
        ("https://mattermost.example.org/hooks/abc\n", "WEBHOOK_URL_INVALID.form"),
        ("https://mattermost.example.org/hooks/" + chr(0x202E), "WEBHOOK_URL_INVALID.form"),
        ("https://mattermöst.example.org/hooks/abc", "WEBHOOK_URL_INVALID.form"),
        ("https://[mattermost.example.org/hooks", "WEBHOOK_URL_INVALID.form"),
        ("", "WEBHOOK_URL_INVALID.scheme"),
        ("https://mattermost.example.org/hooks/" + "a" * 2048, "WEBHOOK_URL_INVALID.length"),
    ],
)
def test_a_url_toon_will_not_post_to_is_refused(url: str, key: str) -> None:
    with pytest.raises(WebhookUrlError) as refusal:
        check_url(url, ALLOWED)
    assert refusal.value.key == key
    assert url.strip() not in str(refusal.value) or not url.strip()


def test_nothing_is_allowed_without_a_list() -> None:
    with pytest.raises(WebhookUrlError) as refusal:
        check_url(HOOK, frozenset())
    assert refusal.value.key == "WEBHOOK_HOST_NOT_ALLOWED"


BELOW_CHAT = frozenset({WebhookServer("example.org", 443, "/chat")})


def test_a_server_with_a_path_takes_only_its_own_webhooks() -> None:
    assert str(check_url("https://example.org/chat/hooks/abc", BELOW_CHAT)) == "example.org/chat"


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("https://example.org/hooks/abc", "WEBHOOK_HOST_NOT_ALLOWED"),
        ("https://example.org/chatter/hooks/abc", "WEBHOOK_HOST_NOT_ALLOWED"),
        ("https://example.org/Chat/hooks/abc", "WEBHOOK_HOST_NOT_ALLOWED"),
        ("https://example.org/other/chat/hooks/abc", "WEBHOOK_HOST_NOT_ALLOWED"),
        ("https://example.org/chat/other/hooks/abc", "WEBHOOK_HOST_NOT_ALLOWED"),
        ("https://example.org/chat/../other/hooks/abc", "WEBHOOK_HOST_NOT_ALLOWED"),
        ("https://example.org/chat/%2e%2e/other/hooks/abc", "WEBHOOK_HOST_NOT_ALLOWED"),
        ("https://example.org/chat%2fhooks/abc", "WEBHOOK_URL_INVALID.form"),
        ("https://example.org/chat/hooks/..%2fabc", "WEBHOOK_URL_INVALID.form"),
        ("https://example.org/chat", "WEBHOOK_URL_INVALID.form"),
        ("https://example.org:8443/chat/hooks/abc", "WEBHOOK_URL_INVALID.port"),
    ],
)
def test_a_server_with_a_path_refuses_everything_beside_it(url: str, key: str) -> None:
    with pytest.raises(WebhookUrlError) as refusal:
        check_url(url, BELOW_CHAT)
    assert refusal.value.key == key


def test_a_host_listed_with_and_without_a_path_takes_any_path() -> None:
    both = BELOW_CHAT | {WebhookServer("example.org", 443)}
    assert str(check_url("https://example.org/other/hooks/abc", both)) == "example.org"
    assert str(check_url("https://example.org/chat/hooks/abc", both)) == "example.org/chat"


# -- Posting ----------------------------------------------------------------


async def test_a_post_sends_the_text_as_json_and_reads_no_answer() -> None:
    seen: list[httpx.Request] = []

    def receiver(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"ok" * 10_000_000)

    async with make_client(httpx.MockTransport(receiver)) as client:
        await post(client, HOOK, "hallo")
    assert len(seen) == 1
    assert seen[0].method == "POST"
    assert str(seen[0].url) == HOOK
    assert json.loads(seen[0].content) == {"text": "hallo", "username": "Toon"}
    assert seen[0].headers["user-agent"] == "Toon"


async def test_a_redirect_is_not_followed() -> None:
    seen: list[str] = []

    def receiver(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://internal.example/admin"})

    async with make_client(httpx.MockTransport(receiver)) as client:
        with pytest.raises(WebhookDeliveryError) as failure:
            await post(client, HOOK, "hallo")
    assert seen == [HOOK]
    assert str(failure.value) == "HTTP 302"
    assert failure.value.refused is False


@pytest.mark.parametrize(
    ("status", "refused"),
    [(400, True), (403, True), (404, True), (408, False), (429, False), (500, False), (501, False), (503, False)],
)
async def test_an_answer_that_is_not_2xx_fails(status: int, refused: bool) -> None:
    async with make_client(httpx.MockTransport(lambda request: httpx.Response(status))) as client:
        with pytest.raises(WebhookDeliveryError) as failure:
            await post(client, HOOK, "hallo")
    assert str(failure.value) == f"HTTP {status}"
    assert failure.value.refused is refused


async def test_a_transport_failure_names_no_url() -> None:
    def receiver(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout(f"timed out connecting to {request.url}", request=request)

    async with make_client(httpx.MockTransport(receiver)) as client:
        with pytest.raises(WebhookDeliveryError) as failure:
            await post(client, HOOK, "hallo")
    assert str(failure.value) == "ConnectTimeout"
    assert failure.value.refused is False
    assert failure.value.__cause__ is None
    assert failure.value.__suppress_context__ is True


@pytest.mark.parametrize("location", ["https://xn--a/", "javascript:1", "http://[::1"])
async def test_a_redirect_that_cannot_be_read_is_a_failed_post(location: str) -> None:
    """httpx reads the Location also when it does not follow it, and raises
    outside its own exceptions on one it cannot parse."""
    answer = httpx.Response(302, headers={"Location": location})
    async with make_client(httpx.MockTransport(lambda request: answer)) as client:
        with pytest.raises(WebhookDeliveryError) as failure:
            await post(client, HOOK, "hallo")
    assert "xn--a" not in str(failure.value)
    assert HOOK not in str(failure.value)


async def test_a_post_ends_at_its_deadline_whatever_the_server_does(monkeypatch) -> None:
    monkeypatch.setattr(webhooks, "POST_DEADLINE_S", 0.05)

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        raise AssertionError("the deadline did not end the post")

    async with make_client(httpx.MockTransport(slow)) as client:
        with pytest.raises(WebhookDeliveryError) as failure:
            await post(client, HOOK, "hallo")
    assert str(failure.value) == "TimeoutError"


async def test_the_url_never_reaches_the_log(caplog) -> None:
    with caplog.at_level(logging.DEBUG):
        async with make_client(httpx.MockTransport(lambda request: httpx.Response(200))) as client:
            await post(client, HOOK, "hallo")
    assert HOOK.rpartition("/")[2] not in caplog.text


async def test_the_client_follows_nothing_and_ignores_proxies_from_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.evil.test:3128")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.evil.test:3128")
    async with make_client() as client:
        assert client.follow_redirects is False
        assert client.trust_env is False
        assert client.timeout == TIMEOUT
        assert client.timeout.connect == 3.0
        assert client.timeout.read == 5.0
        # trust_env=False: httpx mounts no proxy from HTTPS_PROXY or ALL_PROXY.
        assert not client._mounts


# -- SMTP -------------------------------------------------------------------


class FakeSmtp:
    """Stands in for smtplib.SMTP and records the conversation."""

    instances: list[FakeSmtp] = []  # noqa: RUF012 - shared on purpose, reset per test
    offers_starttls = True
    goodbye: Exception | None = None
    refusal: Exception | None = None

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.host, self.port, self.timeout = host, port, timeout
        self.calls: list[tuple] = []
        FakeSmtp.instances.append(self)

    def __enter__(self) -> FakeSmtp:
        return self

    def __exit__(self, *exc) -> None:
        self.calls.append(("quit",))
        if self.goodbye is not None:
            raise self.goodbye

    def starttls(self, context: ssl.SSLContext) -> None:
        if not self.offers_starttls:
            raise smtplib.SMTPNotSupportedError("STARTTLS extension not supported by server.")
        self.calls.append(("starttls", context.verify_mode, context.check_hostname))

    def login(self, user: str, password: str) -> None:
        self.calls.append(("login", user, password))

    def send_message(self, message) -> None:
        if self.refusal is not None:
            raise self.refusal
        self.calls.append(("send", message["To"]))


@pytest.fixture
def fake_smtp(monkeypatch) -> type[FakeSmtp]:
    FakeSmtp.instances = []
    FakeSmtp.offers_starttls = True
    FakeSmtp.goodbye = None
    FakeSmtp.refusal = None
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    return FakeSmtp


def _message():
    return build_email(_batch(), lang="en", to="lid@example.nl", sender="noreply@example.org", now=NOW)


async def test_starttls_verifies_then_logs_in_then_sends(fake_smtp) -> None:
    mailer = SmtpMailer(
        _settings(smtp_host="relay.example", smtp_from="noreply@example.org", smtp_username="u", smtp_password="p")
    )
    await mailer.send(_message())
    (smtp,) = fake_smtp.instances
    assert (smtp.host, smtp.port, smtp.timeout) == ("relay.example", 587, SMTP_TIMEOUT_S)
    assert smtp.calls == [
        ("starttls", ssl.CERT_REQUIRED, True),
        ("login", "u", "p"),
        ("send", "lid@example.nl"),
        ("quit",),
    ]


async def test_starttls_that_is_not_offered_fails_and_never_falls_back(fake_smtp) -> None:
    fake_smtp.offers_starttls = False
    mailer = SmtpMailer(
        _settings(smtp_host="relay.example", smtp_from="noreply@example.org", smtp_username="u", smtp_password="p")
    )
    with pytest.raises(smtplib.SMTPNotSupportedError):
        await mailer.send(_message())
    (smtp,) = fake_smtp.instances
    assert ("login", "u", "p") not in smtp.calls
    assert not [call for call in smtp.calls if call[0] == "send"]


async def test_without_tls_and_without_an_account_it_only_sends(fake_smtp) -> None:
    mailer = SmtpMailer(_settings(smtp_host="relay.example", smtp_port=2525, smtp_from="a@b.nl", smtp_tls="none"))
    await mailer.send(_message())
    (smtp,) = fake_smtp.instances
    assert smtp.port == 2525
    assert smtp.calls == [("send", "lid@example.nl"), ("quit",)]


async def test_an_error_on_the_goodbye_is_no_failure(fake_smtp) -> None:
    """The server took the message: trying again would send it twice."""
    fake_smtp.goodbye = smtplib.SMTPResponseException(451, b"later")
    mailer = SmtpMailer(_settings(smtp_host="relay.example", smtp_from="a@b.nl", smtp_tls="none"))
    await mailer.send(_message())
    (smtp,) = fake_smtp.instances
    assert smtp.calls == [("send", "lid@example.nl"), ("quit",)]


async def test_a_message_the_server_refuses_is_a_failure(fake_smtp) -> None:
    fake_smtp.refusal = smtplib.SMTPDataError(554, b"no")
    mailer = SmtpMailer(_settings(smtp_host="relay.example", smtp_from="a@b.nl", smtp_tls="none"))
    with pytest.raises(smtplib.SMTPDataError):
        await mailer.send(_message())


def test_the_mailer_never_shows_its_password() -> None:
    mailer = SmtpMailer(
        _settings(smtp_host="relay.example", smtp_from="a@b.nl", smtp_username="u", smtp_password="geheim-wachtwoord")
    )
    assert "geheim-wachtwoord" not in repr(mailer)
    assert repr(mailer) == "SmtpMailer(relay.example:587, starttls=True)"

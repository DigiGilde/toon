"""Tests for `toon site mattermost`. The stub server of test_cli.py plays both
Toon (`/-/api/v1/`) and Mattermost (`/api/v4/`)."""

from __future__ import annotations

import getpass
import io
import json
import sys
import warnings
from typing import Any

import httpx
import pytest
import toon_cli as cli
from test_cli import _store_session
from test_feedback import Answer, _json, _problem, _router
from toon_cli import mattermost

SITE = "team-aurora/website"
TOON = f"/-/api/v1/sites/{SITE}/feedback-webhook"
CHANNEL = "/api/v4/teams/name/aurora/channels/name/site-feedback"
HOOKS = "/api/v4/hooks/incoming"
CHANNEL_ID = "c" * 26
HOOK_ID = "h" * 26
TOKEN = "mattermosttoken1234567890a"


def _status(stub_server, **over: Any) -> Answer:
    status = {
        "available": True,
        "allowedHosts": [f"127.0.0.1:{stub_server.server_address[1]}"],
        "configured": False,
        "host": None,
        "language": None,
        "setAt": None,
        "groupHost": None,
        "groupLanguage": None,
    }
    return _json(200, status | over)


def _refusal(status: int, message: str = "server says so") -> Answer:
    return _json(status, {"id": "api.some.error", "message": message, "status_code": status})


@pytest.fixture
def routes(stub_server) -> dict[tuple[str, str], Any]:
    """Both servers saying yes; a test replaces the answer it is about."""
    answers: dict[tuple[str, str], Any] = {
        ("GET", TOON): _status(stub_server),
        ("GET", CHANNEL): _json(200, {"id": CHANNEL_ID, "display_name": "Site Feedback"}),
        ("POST", HOOKS): _json(201, {"id": HOOK_ID}),
        ("PUT", TOON): _status(stub_server, configured=True, host="127.0.0.1", language="nl"),
        ("DELETE", f"{HOOKS}/{HOOK_ID}"): _json(200, {"status": "OK"}),
    }
    _router(stub_server, answers)
    return answers


@pytest.fixture
def mattermost_env(monkeypatch) -> str:
    monkeypatch.setenv("MATTERMOST_TOKEN", TOKEN)
    return TOKEN


@pytest.fixture(autouse=True)
def _no_token_from_outside(monkeypatch):
    monkeypatch.delenv("MATTERMOST_TOKEN", raising=False)


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _calls(stub_server) -> list[tuple[str, str]]:
    return [(record["method"], record["path"]) for record in stub_server.requests]


def _run(host: str, *argv: str) -> int:
    return cli.main(["site", "mattermost", SITE, *argv, "--host", host])


def _link(host: str) -> str:
    return f"{host}/aurora/channels/site-feedback"


# --- setting a channel -----------------------------------------------------------


def test_makes_a_webhook_and_gives_toon_its_address(stub_server, host, routes, token_env, mattermost_env, capsys):
    assert _run(host, _link(host), "--language", "nl") == 0

    assert _calls(stub_server) == [("GET", TOON), ("GET", CHANNEL), ("POST", HOOKS), ("PUT", TOON)]
    status, channel, hook, stored = stub_server.requests
    assert json.loads(hook["body"]) == {
        "channel_id": CHANNEL_ID,
        "display_name": "Toon feedback",
        "description": f"New feedback on {host}/{SITE}",
        "channel_locked": True,
    }
    assert json.loads(stored["body"]) == {"url": f"{host}/hooks/{HOOK_ID}", "language": "nl"}
    # Each server gets its own token and never the other's.
    assert [record["headers"]["Authorization"] for record in (status, stored)] == ["Bearer tok"] * 2
    assert [record["headers"]["Authorization"] for record in (channel, hook)] == [f"Bearer {TOKEN}"] * 2
    captured = capsys.readouterr()
    assert f"New feedback on {SITE} is now posted in 'Site Feedback'" in captured.out
    assert ", in Dutch." in captured.out
    assert "not the text or who sent it" in captured.out
    assert f"{host}/{SITE}/feedback" in captured.out
    assert "still exists" not in captured.out
    assert captured.err == ""
    assert TOKEN not in captured.out
    assert HOOK_ID not in captured.out


def test_without_a_language_toon_picks_it(stub_server, host, routes, token_env, mattermost_env):
    assert _run(host, _link(host)) == 0

    assert "language" not in json.loads(stub_server.requests[-1]["body"])


def test_a_mattermost_under_a_path_keeps_that_path(stub_server, host, routes, token_env, mattermost_env):
    for method, path in (("GET", CHANNEL), ("POST", HOOKS)):
        routes[(method, f"/chat{path}")] = routes.pop((method, path))

    assert _run(host, f"{host}/chat/Aurora/channels/Site-Feedback/?x=1#top") == 0

    assert json.loads(stub_server.requests[-1]["body"])["url"] == f"{host}/chat/hooks/{HOOK_ID}"


def test_a_channel_without_a_name_is_named_as_in_the_link(host, routes, token_env, mattermost_env, capsys):
    routes[("GET", CHANNEL)] = _json(200, {"id": CHANNEL_ID, "display_name": 7})

    assert _run(host, _link(host)) == 0
    assert "posted in 'site-feedback'" in capsys.readouterr().out


def test_the_name_of_a_channel_cannot_forge_a_line(host, routes, token_env, mattermost_env, capsys):
    routes[("GET", CHANNEL)] = _json(200, {"id": CHANNEL_ID, "display_name": "a\nError: \x1b[31mb"})

    assert _run(host, _link(host)) == 0
    assert "'a Error:  [31mb'" in capsys.readouterr().out


def test_the_toon_session_is_looked_up_again_after_the_prompt(
    stub_server, host, routes, memory_keyring, mattermost_env, monkeypatch
):
    _store_session(host)
    tokens = iter(["before", "after"])
    monkeypatch.setattr(mattermost, "_get_member_token", lambda _host: next(tokens))

    assert _run(host, _link(host)) == 0

    by_call = {(r["method"], r["path"]): r["headers"]["Authorization"] for r in stub_server.requests}
    assert (by_call[("GET", TOON)], by_call[("PUT", TOON)]) == ("Bearer before", "Bearer after")


# --- refused before a token is asked for or sent -----------------------------------


@pytest.mark.parametrize(
    "link",
    [
        "",
        "site-feedback",
        "~site-feedback",
        "https://mattermost.example.org",
        "https://mattermost.example.org/aurora",
        "https://mattermost.example.org/aurora/channels/",
        "https://mattermost.example.org/aurora/messages/@piet",
        "https://mattermost.example.org/aurora/pl/abc",
        "https://mattermost.example.org/../aurora/channels/x",
        "https://mattermost.example.org/aurora/channels/x/y",
        "https://mattermost.example.org/aurora/channels/é",
        "https://user:geheim@mattermost.example.org/aurora/channels/x",
        "https://mattermost.example.org:geheim/aurora/channels/x",
        "https://[geheim/aurora/channels/x",
        "https:///aurora/channels/x",
        "ftp://mattermost.example.org/aurora/channels/x",
    ],
)
def test_a_link_that_is_no_channel_link_is_refused_unquoted(no_request, token_env, mattermost_env, capsys, link):
    assert _run("https://toon.example", link) == 2

    captured = capsys.readouterr()
    assert "must look like https://<server>/<team>/channels/<channel>" in captured.err
    assert "geheim" not in captured.err


def test_an_http_link_is_refused(no_request, token_env, mattermost_env, capsys):
    assert _run("https://toon.example", "http://mattermost.example.org/aurora/channels/x") == 2
    assert "https://" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("link", "host"),
    [
        ("https://Mattermost.example.org/a/channels/b", "mattermost.example.org"),
        ("https://mattermost.example.org:443/a/channels/b", "mattermost.example.org"),
        ("https://mattermost.example.org:8443/a/channels/b", "mattermost.example.org:8443"),
        ("  https://mattermost.example.org/a/channels/b\n", "mattermost.example.org"),
    ],
)
def test_the_host_is_compared_the_way_toon_lists_it(link, host):
    assert mattermost._parse_channel_link(link).host == host


@pytest.mark.parametrize(
    ("link", "allowed", "may"),
    [
        ("https://example.org/chat/aurora/channels/x", "example.org/chat", True),
        ("https://example.org/chat/aurora/channels/x", "example.org", True),
        ("https://example.org:8443/chat/aurora/channels/x", "example.org:8443/chat", True),
        ("https://example.org/aurora/channels/x", "example.org/chat", False),
        ("https://example.org/other/aurora/channels/x", "example.org/chat", False),
        ("https://example.org/chat/deeper/aurora/channels/x", "example.org/chat", False),
        ("https://example.org/chat2/aurora/channels/x", "example.org/chat", False),
        ("https://example.org:8443/chat/aurora/channels/x", "example.org/chat", False),
    ],
)
def test_a_path_in_the_list_has_to_be_the_one_of_the_link(link, allowed, may):
    assert mattermost._may_post_to(mattermost._parse_channel_link(link), [allowed]) is may


def test_another_service_on_the_host_of_mattermost_never_gets_the_token(
    stub_server, host, routes, token_env, mattermost_env, capsys
):
    server = f"127.0.0.1:{stub_server.server_address[1]}"
    routes[("GET", TOON)] = _status(stub_server, allowedHosts=[f"{server}/chat"])

    assert _run(host, _link(host)) == 1
    assert _calls(stub_server) == [("GET", TOON)]
    assert f"does not post to {server}, only to: {server}/chat" in capsys.readouterr().err


def test_a_bad_site_is_refused(no_request, token_env):
    assert cli.main(["site", "mattermost", "website", "--host", "https://toon.example"]) == 2


def test_a_server_toon_does_not_post_to_never_gets_the_token(
    stub_server, host, routes, token_env, mattermost_env, capsys
):
    assert _run(host, "https://elsewhere.example.org/aurora/channels/x") == 1

    assert _calls(stub_server) == [("GET", TOON)]
    err = capsys.readouterr().err
    assert "does not post to elsewhere.example.org, only to: 127.0.0.1:" in err


@pytest.mark.parametrize("hosts", [[], None, "mattermost.example.org", [3]])
def test_a_toon_that_allows_no_server_stops_here(
    stub_server, host, routes, token_env, mattermost_env, capsys, hosts
):
    routes[("GET", TOON)] = _status(stub_server, allowedHosts=hosts)

    assert _run(host, _link(host)) == 1
    assert _calls(stub_server) == [("GET", TOON)]
    assert "TOON_FEEDBACK_WEBHOOK_HOSTS" in capsys.readouterr().err


def test_without_the_role_nothing_reaches_mattermost(stub_server, host, routes, token_env, mattermost_env, capsys):
    routes[("GET", TOON)] = _problem(403, "This needs at least the role admin.")

    assert _run(host, _link(host)) == 1
    assert _calls(stub_server) == [("GET", TOON)]
    assert "role admin" in capsys.readouterr().err


def test_a_channel_that_is_set_is_replaced_only_when_asked(
    stub_server, host, routes, token_env, mattermost_env, capsys
):
    routes[("GET", TOON)] = _status(stub_server, configured=True, host="old.example.org")

    assert _run(host, _link(host)) == 1
    assert _calls(stub_server) == [("GET", TOON)]
    assert "already posts to a channel on old.example.org. Pass --replace" in capsys.readouterr().err

    assert _run(host, _link(host), "--replace") == 0
    assert "still exists on old.example.org" in capsys.readouterr().out


# --- the token ---------------------------------------------------------------------


def test_a_terminal_asks_for_the_token_without_showing_it(stub_server, host, routes, token_env, monkeypatch, capsys):
    prompts = []

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return f" {TOKEN}\n"

    monkeypatch.setattr(sys, "stdin", _Terminal())
    monkeypatch.setattr(getpass, "getpass", ask)

    assert _run(host, _link(host)) == 0

    assert prompts == [f"Mattermost token for {host.removeprefix('http://')} (hidden, not stored): "]
    assert stub_server.requests[1]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in "".join(capsys.readouterr())


@pytest.mark.parametrize("stdin", [None, io.StringIO(TOKEN)])
def test_without_a_terminal_it_refuses_instead_of_waiting(
    stub_server, host, routes, token_env, monkeypatch, capsys, stdin
):
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(getpass, "getpass", lambda _prompt: pytest.fail("asked for a token"))

    assert _run(host, _link(host)) == 2

    assert _calls(stub_server) == [("GET", TOON)]
    err = capsys.readouterr().err
    assert "terminal of your own" in err
    assert "MATTERMOST_TOKEN" in err


def test_a_terminal_that_cannot_hide_the_token_is_refused(stub_server, host, routes, token_env, monkeypatch, capsys):
    def ask(_prompt: str) -> str:
        warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning, stacklevel=2)
        return pytest.fail("read the token in the clear")

    monkeypatch.setattr(sys, "stdin", _Terminal())
    monkeypatch.setattr(getpass, "getpass", ask)

    assert _run(host, _link(host)) == 2
    assert _calls(stub_server) == [("GET", TOON)]
    assert "cannot hide" in capsys.readouterr().err


@pytest.mark.parametrize("answer", ["", "  ", EOFError(), KeyboardInterrupt()])
def test_no_token_at_the_prompt_changes_nothing(stub_server, host, routes, token_env, monkeypatch, capsys, answer):
    def ask(_prompt: str) -> str:
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(sys, "stdin", _Terminal())
    monkeypatch.setattr(getpass, "getpass", ask)

    assert _run(host, _link(host)) == 2
    assert _calls(stub_server) == [("GET", TOON)]
    assert "nothing changed" in capsys.readouterr().err


@pytest.mark.parametrize("token", ["Bearer geheim", "geheim\x07", "gehéim", "geheim\nX-Other: 1"])
def test_a_token_that_is_none_is_refused_unquoted(stub_server, host, routes, token_env, monkeypatch, capsys, token):
    monkeypatch.setenv("MATTERMOST_TOKEN", token)

    assert _run(host, _link(host)) == 2
    assert _calls(stub_server) == [("GET", TOON)]
    err = capsys.readouterr().err
    assert "The token in MATTERMOST_TOKEN is not a token" in err
    assert "geh" not in err


# --- Mattermost refuses ------------------------------------------------------------


@pytest.mark.parametrize("step", [("GET", CHANNEL), ("POST", HOOKS)])
@pytest.mark.parametrize(
    ("status", "says"),
    [
        (401, "does not accept this token"),
        (403, "right to manage incoming webhooks"),
        (404, "no such team or channel"),
        (501, "Incoming webhooks are turned off"),
        (500, "unexpected answer"),
        (302, "unexpected answer"),
    ],
)
def test_a_refusal_of_mattermost_is_explained_and_toon_keeps_its_channel(
    stub_server, host, routes, token_env, mattermost_env, capsys, step, status, says
):
    routes[step] = _refusal(status)

    assert _run(host, _link(host)) == 1

    assert ("PUT", TOON) not in _calls(stub_server)
    err = capsys.readouterr().err
    assert says in err
    assert f"HTTP {status} from 127.0.0.1:" in err
    assert ": server says so" in err


def test_a_refusal_without_a_message_still_names_the_status(host, routes, token_env, mattermost_env, capsys):
    routes[("GET", CHANNEL)] = (403, b"<html>", "text/html")

    assert _run(host, _link(host)) == 1
    assert capsys.readouterr().err.rstrip().endswith(host.removeprefix("http://"))


@pytest.mark.parametrize("step", [("GET", CHANNEL), ("POST", HOOKS)])
@pytest.mark.parametrize("data", [{}, {"id": 3}, {"id": "../../users/me"}, {"id": "H" * 26}, {"id": HOOK_ID + "\n"}])
def test_an_answer_without_a_mattermost_id_goes_no_further(
    stub_server, host, routes, token_env, mattermost_env, capsys, step, data
):
    routes[step] = _json(200 if step[0] == "GET" else 201, data)

    assert _run(host, _link(host)) == 1
    assert ("PUT", TOON) not in _calls(stub_server)
    assert "Is this the address of Mattermost itself" in capsys.readouterr().err


# --- Toon refuses, or the connection goes --------------------------------------------


def test_what_toon_refuses_is_removed_from_mattermost_again(
    stub_server, host, routes, token_env, mattermost_env, capsys
):
    routes[("PUT", TOON)] = _problem(422, "This installation does not post to that host.")

    assert _run(host, _link(host)) == 1

    assert _calls(stub_server)[-1] == ("DELETE", f"{HOOKS}/{HOOK_ID}")
    assert stub_server.requests[-1]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "does not post to that host" in captured.err
    assert "has been removed again" in captured.err


def test_a_webhook_that_cannot_be_removed_is_named(host, routes, token_env, mattermost_env, capsys):
    routes[("PUT", TOON)] = _problem(403, "This needs at least the role admin.")
    routes[("DELETE", f"{HOOKS}/{HOOK_ID}")] = _refusal(403)

    assert _run(host, _link(host)) == 1
    assert "remove 'Toon feedback' there under Integrations > Incoming Webhooks" in capsys.readouterr().err


def test_an_error_of_toon_leaves_the_webhook_since_it_may_be_in_use(
    stub_server, host, routes, token_env, mattermost_env, capsys
):
    routes[("PUT", TOON)] = _problem(500, "Internal error")

    assert _run(host, _link(host)) == 1
    assert _calls(stub_server)[-1] == ("PUT", TOON)
    err = capsys.readouterr().err
    assert "Internal error" in err
    assert "may or may not have stored" in err


@pytest.mark.parametrize(
    ("lost", "says"),
    [
        (("GET", TOON), "could not connect"),
        (("GET", CHANNEL), "could not connect"),
        (("POST", HOOKS), "could not connect"),
        (("PUT", TOON), "may or may not have stored"),
    ],
)
def test_a_lost_connection_is_an_error_that_names_no_secret(
    host, routes, token_env, mattermost_env, monkeypatch, capsys, lost, says
):
    real = cli.transport._http

    def http(method, url, **kwargs):
        if (method, httpx.URL(url).path) == lost:
            raise httpx.ReadTimeout("timed out")
        return real(method, url, **kwargs)

    monkeypatch.setattr(cli.transport, "_http", http)

    assert _run(host, _link(host)) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert says in captured.err
    assert TOKEN not in captured.err
    assert HOOK_ID not in captured.err


# --- showing what is set -------------------------------------------------------------


def _shown(stub_server, host, routes, capsys, /, **over: Any) -> str:
    routes[("GET", TOON)] = _status(stub_server, allowedHosts=["chat.example.org"], **over)
    assert _run(host) == 0
    assert _calls(stub_server) == [("GET", TOON)]
    return capsys.readouterr().out


def test_shows_the_channel_of_the_site(stub_server, host, routes, token_env, capsys):
    out = _shown(
        stub_server, host, routes, capsys, configured=True, host="chat.example.org", language="en",
        setAt="2026-12-01T10:00:00Z", groupHost="group.example.org",
    )  # fmt: skip
    assert "its own Mattermost channel on chat.example.org, in English, set at 2026-12-01T10:00:00Z." in out
    assert f"toon site mattermost {SITE} <channel link> --replace" in out


def test_shows_a_channel_with_a_language_it_does_not_know(stub_server, host, routes, token_env, capsys):
    out = _shown(stub_server, host, routes, capsys, configured=True, host="chat.example.org", language="fy")
    assert "its own Mattermost channel on chat.example.org.\n" in out


def test_shows_the_channel_of_the_group(stub_server, host, routes, token_env, capsys):
    out = _shown(stub_server, host, routes, capsys, groupHost="example.org/chat", groupLanguage="nl")
    assert "goes to the one of its group, on example.org/chat, in Dutch.\n" in out
    assert "--replace" not in out


def test_shows_that_nothing_is_set_and_which_servers_are_allowed(stub_server, host, routes, token_env, capsys):
    out = _shown(stub_server, host, routes, capsys)
    assert "to no Mattermost channel" in out
    assert "This Toon may post to: chat.example.org" in out


def test_shows_that_this_toon_posts_to_no_mattermost(stub_server, host, routes, token_env, capsys):
    routes[("GET", TOON)] = _status(stub_server, available=False, allowedHosts=[])

    assert _run(host) == 0
    out = capsys.readouterr().out
    assert "TOON_FEEDBACK_WEBHOOK_HOSTS" in out
    assert "Set a channel with" not in out


def test_showing_needs_the_role_too(host, routes, token_env, capsys):
    routes[("GET", TOON)] = _problem(403, "This needs at least the role admin.")

    assert _run(host) == 1
    assert "role admin" in capsys.readouterr().err


@pytest.mark.parametrize("flag", [["--replace"], ["--language", "nl"]])
def test_the_flags_of_a_change_need_a_channel(no_request, token_env, capsys, flag):
    assert _run("https://toon.example", *flag) == 2
    assert "go with a channel link" in capsys.readouterr().err

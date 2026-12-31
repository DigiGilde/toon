"""toon_cli.feedback_issue and actions/feedback: the issue with the counts of
open feedback. Toon is the stub server, GitHub a fake API on a mock transport,
and for the action itself a path on the same stub server."""

from __future__ import annotations

import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

import httpx
import pytest
import yaml
from test_cli import _audience, _json_step, _sequence_responder
from test_github import (
    BOT,
    SOMEONE,
    TOKEN_OWNER,
    FakeGitHub,
    _github_unreachable,
    _token_without_an_owner,
)
from toon_cli import config, feedback_issue
from toon_cli.feedback_issue import LABEL, Counts, Open, make_body, markers

SITE = "team-aurora/website"
SITE_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"
COUNTS_PATH = "/-/api/v1/sites/team-aurora/website/feedback-counts"
TODAY = "2026-01-02"
NONE = {"new": 0, "seen": 0}
SOME = {
    "live": {"new": 2, "seen": 1},
    "previews": [{"ref": "pr-42", "new": 1, "seen": 0}],
    "otherPreviews": {"new": 0, "seen": 3},
}
NOTHING = {"live": NONE, "previews": [], "otherPreviews": NONE}


class _Clock(datetime):
    """Stands still at the start of TODAY in UTC."""

    @classmethod
    def now(cls, tz=None):
        return datetime.fromisoformat(f"{TODAY}T00:30:00+00:00").astimezone(tz)


@pytest.fixture
def fake() -> FakeGitHub:
    fake = FakeGitHub()
    fake.on("GET", "/issues", [])
    fake.on("GET", f"/labels/{LABEL}", {"name": LABEL})
    fake.on("POST", "/issues", {"number": 5, "labels": [{"name": LABEL}]})
    fake.on("PATCH", "/issues/5", {})
    return fake


@pytest.fixture(autouse=True)
def runner(monkeypatch, host):
    """A job with `id-token: write` and `issues: write`."""
    monkeypatch.setenv("GITHUB_TOKEN", "ghs-token")
    monkeypatch.setenv("GITHUB_API_URL", "https://api.github.test")
    monkeypatch.setenv("GITHUB_REPOSITORY", "digigilde/website")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", f"{host}/oidc-token")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "runner-bearer")
    monkeypatch.delenv("TOON_SITE_ID", raising=False)
    monkeypatch.setattr(feedback_issue, "datetime", _Clock)


def _toon(stub_server, *answers, tokens=("oidc-jwt",)) -> None:
    stub_server.responder = _sequence_responder(
        {
            "/oidc-token": [_json_step(200, {"value": token}) for token in tokens],
            COUNTS_PATH: [answer if callable(answer) else _json_step(200, answer) for answer in answers],
        }
    )


def _run(fake: FakeGitHub, host: str, *extra: str) -> int:
    return feedback_issue.run(
        ["--site", SITE, "--host", host, *extra], transport=httpx.MockTransport(fake.handler)
    )


def _body(host: str, answer: dict, *, site: str | None = SITE, site_id: str | None = None) -> str:
    return make_body(markers(host, SITE, site_id)[0], feedback_issue.parse_counts(answer), host, site, TODAY)


def _issue(body: str, **values) -> dict:
    return {
        "number": 5,
        "title": f"Feedback on Toon: {SITE}",
        "body": body,
        "state": "open",
        "user": BOT,
        **values,
    }


# --- the life of the issue ---------------------------------------------------


def test_the_first_open_feedback_opens_an_issue_with_numbers_and_links(stub_server, host, fake, capsys):
    _toon(stub_server, SOME)

    assert _run(fake, host) == 0

    [issue] = fake.sent("POST", "/issues")
    assert issue["title"] == "Feedback on Toon: team-aurora/website"
    assert issue["labels"] == [LABEL]
    assert issue["body"].splitlines()[0] == markers(host, SITE, None)[0]
    assert "7 open feedback items wait in Toon." in issue["body"]
    assert f"| [Live site]({host}/{SITE}/feedback?target=live) | 2 | 1 |" in issue["body"]
    assert f"| [Preview pr-42]({host}/{SITE}/feedback?target=preview&ref=pr-42) (#42) | 1 | 0 |" in issue["body"]
    assert f"| [Other previews]({host}/{SITE}/feedback) | 0 | 3 |" in issue["body"]
    assert f"Checked on {TODAY} (UTC)." in issue["body"]
    assert fake.sent("POST", "/labels") == []
    assert "Opened issue #5." in capsys.readouterr().out


def test_the_label_is_made_when_the_repository_has_none(stub_server, host, fake):
    _toon(stub_server, SOME)
    fake.on("GET", f"/labels/{LABEL}", httpx.Response(404, json={"message": "Not Found"}))
    fake.on("POST", "/labels", {})

    assert _run(fake, host) == 0
    assert [label["name"] for label in fake.sent("POST", "/labels")] == [LABEL]


def test_a_label_that_cannot_be_read_stops_before_an_issue_without_it(stub_server, host, fake):
    """The next run would not find that issue and open another."""
    _toon(stub_server, SOME)
    fake.on("GET", f"/labels/{LABEL}", httpx.Response(500, text="oops"))

    assert _run(fake, host) == 1
    assert fake.calls("POST") == []


def test_changed_counts_edit_the_same_issue(stub_server, host, fake, capsys):
    _toon(stub_server, SOME)
    fake.on("GET", "/issues", [_issue(_body(host, {**SOME, "live": NONE}))])

    assert _run(fake, host) == 0
    assert fake.sent("PATCH", "/issues/5") == [{"body": _body(host, SOME)}]
    assert "Updated issue #5." in capsys.readouterr().out


def test_nothing_is_written_when_nothing_changed(stub_server, host, fake, capsys):
    """GitHub gives back the line endings of its web editor after an edit there."""
    _toon(stub_server, SOME)
    fake.on("GET", "/issues", [_issue(_body(host, SOME).replace("\n", "\r\n") + "\r\n")])

    assert _run(fake, host) == 0
    assert fake.calls() == [("GET", "/issues")]
    assert "Issue #5 is up to date." in capsys.readouterr().out


def test_the_issue_closes_once_everything_is_resolved(stub_server, host, fake, capsys):
    _toon(stub_server, NOTHING)
    fake.on("GET", "/issues", [_issue(_body(host, SOME))])

    assert _run(fake, host) == 0
    assert fake.sent("PATCH", "/issues/5") == [
        {"body": _body(host, NOTHING), "state": "closed", "state_reason": "completed"}
    ]
    assert "No open feedback." in _body(host, NOTHING)
    assert "Closed issue #5." in capsys.readouterr().out


def test_an_issue_closed_by_hand_opens_again_while_feedback_is_open(stub_server, host, fake, capsys):
    _toon(stub_server, SOME)
    fake.on("GET", "/issues", [_issue(_body(host, SOME), state="closed")])

    assert _run(fake, host) == 0
    assert fake.sent("PATCH", "/issues/5") == [{"state": "open"}]
    assert "Reopened issue #5." in capsys.readouterr().out


@pytest.mark.parametrize("closed_issue", [True, False])
def test_without_feedback_and_without_an_open_issue_nothing_is_written(stub_server, host, fake, closed_issue):
    _toon(stub_server, NOTHING)
    fake.on("GET", "/issues", [_issue(markers(host, SITE, None)[0], state="closed")] if closed_issue else [])

    assert _run(fake, host) == 0
    assert fake.calls() == [("GET", "/issues")]


# --- which issue is ours -----------------------------------------------------


def test_a_planted_issue_another_site_and_a_pull_request_are_left_alone(stub_server, host, fake):
    _toon(stub_server, SOME)
    body = _body(host, SOME)
    fake.on_user(_token_without_an_owner)
    fake.on(
        "GET",
        "/issues",
        [
            _issue(body, number=1, user=SOMEONE),
            _issue(body, number=2, user=None),
            _issue(body.replace(markers(host, SITE, None)[0], markers(host, "team-aurora/website-2", None)[0]), number=3),
            _issue(f"Quoted:\n{body}", number=4),
            _issue(body, number=6, pull_request={}),
            {**_issue(""), "number": 7, "body": None},
        ],
    )

    assert _run(fake, host) == 0
    assert fake.calls("PATCH") == []
    assert len(fake.sent("POST", "/issues")) == 1


def test_an_issue_written_with_a_personal_token_is_found_back(stub_server, host, fake):
    _toon(stub_server, SOME)
    fake.on_user(TOKEN_OWNER)
    fake.on("GET", "/issues", [_issue(_body(host, SOME), user=TOKEN_OWNER)])

    assert _run(fake, host) == 0
    assert fake.calls("POST") == []


def test_an_open_issue_goes_before_a_newer_closed_one(stub_server, host, fake):
    _toon(stub_server, NOTHING)
    body = _body(host, SOME)
    fake.on("GET", "/issues", [_issue(body, number=9, state="closed"), _issue(body), _issue(body, number=3)])

    assert _run(fake, host) == 0
    assert fake.calls("PATCH") == [("PATCH", "/issues/5")]


def test_the_issue_from_before_the_site_id_is_taken_over(stub_server, host, fake):
    _toon(stub_server, SOME)
    fake.on("GET", "/issues", [_issue(_body(host, SOME))])

    assert _run(fake, host, "--site-id", SITE_ID.upper()) == 0

    assert fake.sent("PATCH", "/issues/5") == [{"body": _body(host, SOME, site_id=SITE_ID)}]
    [oidc] = [r for r in stub_server.requests if r["path"].startswith("/oidc-token")]
    assert _audience(oidc) == f"{host}/-/sites/{SITE_ID}"


def test_an_issue_by_address_is_left_to_its_own_workflow_once_there_is_one_by_id(stub_server, host, fake):
    """Else two workflows, one with and one without the id, open a new issue every hour."""
    _toon(stub_server, SOME)
    by_id = _issue(_body(host, SOME, site_id=SITE_ID), state="closed")
    fake.on("GET", "/issues", [_issue(_body(host, SOME), number=9), by_id])

    assert _run(fake, host, "--site-id", SITE_ID) == 0
    assert fake.calls("PATCH") == [("PATCH", "/issues/5")]


def test_the_same_address_on_another_instance_has_an_issue_of_its_own(stub_server, host, fake):
    _toon(stub_server, NOTHING)
    fake.on("GET", "/issues", [_issue(_body("https://beheer.toon.example", SOME))])

    assert _run(fake, host) == 0
    assert fake.calls() == [("GET", "/issues")]


def test_an_issue_that_got_no_label_is_closed_and_fails_the_run(stub_server, host, fake, capsys):
    """No later run would find it, and each would open another."""
    _toon(stub_server, SOME)
    fake.on("POST", "/issues", {"number": 5, "labels": []})

    assert _run(fake, host) == 1
    assert fake.sent("PATCH", "/issues/5") == [{"state": "closed", "state_reason": "not_planned"}]
    assert "may not set labels" in capsys.readouterr().err


def test_after_a_rename_the_site_id_finds_the_issue_and_the_title_follows(stub_server, host, fake):
    _toon(stub_server, SOME)
    fake.on(
        "GET", "/issues", [_issue(_body(host, SOME, site_id=SITE_ID), title="Feedback on Toon: team-aurora/oud")]
    )

    assert _run(fake, host, "--site-id", SITE_ID) == 0
    assert fake.sent("PATCH", "/issues/5") == [{"title": f"Feedback on Toon: {SITE}"}]


# --- what the issue says -----------------------------------------------------


def test_a_hidden_site_is_nowhere_in_the_issue_or_the_log(stub_server, host, fake, capsys):
    _toon(stub_server, SOME)

    assert _run(fake, host, "--site-id", SITE_ID, "--hide-site") == 0

    [issue] = fake.sent("POST", "/issues")
    captured = capsys.readouterr()
    for text in (issue["title"], issue["body"], captured.out, captured.err):
        for secret in ("aurora", "website", SITE_ID):
            assert secret not in text
    assert "| Preview pr-42 (#42) | 1 | 0 |" in issue["body"]


@pytest.mark.parametrize("site", ["Team-Aurora/website", "team-aurora/website "])
@pytest.mark.parametrize("hidden", [True, False])
def test_a_mistyped_site_is_quoted_only_when_it_may_be_seen(stub_server, host, fake, capsys, site, hidden):
    """A runner masks a secret as a whole, not the part an error quotes."""
    extra = ["--hide-site"] if hidden else []
    argv = ["--site", site, "--host", host, "--site-id", SITE_ID, *extra]
    assert feedback_issue.run(argv, transport=httpx.MockTransport(fake.handler)) == 2
    error = capsys.readouterr().err.lower()
    assert ("aurora" in error or "website" in error) is not hidden
    assert stub_server.requests == []


def test_hiding_the_site_needs_the_site_id(stub_server, host, fake, capsys):
    assert _run(fake, host, "--hide-site") == 2
    assert "needs its site id" in capsys.readouterr().err
    assert stub_server.requests == []


def test_one_item_reads_as_one_and_rows_without_feedback_stay_out():
    body = make_body("m", Counts(Open(0, 0), [(7, Open(0, 1)), (3, Open(0, 0))], Open(0, 0)), "h", SITE, TODAY)
    assert "1 open feedback item waits in Toon." in body
    assert "Live site" not in body
    assert "Other previews" not in body
    assert "pr-3" not in body


def test_a_long_list_of_previews_ends_in_one_row_and_loses_no_number():
    previews = [(number, Open(1, 2)) for number in range(300, 0, -1)]
    counts = Counts(Open(0, 0), previews, Open(1, 0))
    body = make_body("m", counts, "https://beheer.toon.example", SITE, TODAY)
    assert f"{counts.total} open feedback items" in body
    assert body.count("| [Preview pr-") == feedback_issue.MAX_PREVIEW_ROWS
    assert f"| [Other previews](https://beheer.toon.example/{SITE}/feedback) | 201 | 400 |" in body
    assert len(body) < 65536


# --- what can go wrong -------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        [],
        {},
        {**SOME, "live": None},
        {**SOME, "live": {"new": -1, "seen": 0}},
        {**SOME, "live": {"new": True, "seen": 0}},
        {**SOME, "live": {"new": "2 | @everyone", "seen": 0}},
        {**SOME, "previews": {}},
        {**SOME, "previews": ["pr-1"]},
        {**SOME, "previews": [{"new": 1, "seen": 0}]},
        {**SOME, "previews": [{"ref": "pr-1\n# Kop", "new": 1, "seen": 0}]},
    ],
)
def test_an_answer_that_is_not_the_counts_never_reaches_github(stub_server, host, fake, capsys, answer):
    _toon(stub_server, _json_step(200, answer))
    assert _run(fake, host) == 1
    assert "unexpected answer from Toon" in capsys.readouterr().err
    assert fake.requests == []


REFUSAL = {"code": "SITE_MOVED", "detail": "This site is now at team-aurora/nieuw."}


def test_a_refusal_leaves_the_issue_as_it_was_and_says_why(stub_server, host, fake, capsys):
    _toon(stub_server, _json_step(409, REFUSAL))
    assert _run(fake, host) == 1
    assert "team-aurora/nieuw" in capsys.readouterr().err
    assert fake.requests == []


@pytest.mark.parametrize(("answer", "shown"), [(REFUSAL, "409 (SITE_MOVED)"), ({}, "409 (no code)")])
def test_a_refusal_for_a_hidden_site_names_the_code_and_not_the_address(
    stub_server, host, fake, capsys, answer, shown
):
    _toon(stub_server, _json_step(409, answer))
    assert _run(fake, host, "--site-id", SITE_ID, "--hide-site") == 1
    error = capsys.readouterr().err
    assert shown in error
    assert "aurora" not in error


def test_a_second_try_carries_a_fresh_token(stub_server, host, fake):
    """Toon accepts an ID token once, and the first try may have reached it."""
    _toon(stub_server, _json_step(503, {}), SOME, tokens=("first", "second"))
    assert _run(fake, host) == 0
    sent = [r["headers"]["Authorization"] for r in stub_server.requests if r["path"] == COUNTS_PATH]
    assert sent == ["Bearer first", "Bearer second"]


def test_a_server_that_cannot_be_reached_is_an_error(stub_server, host, fake, capsys, monkeypatch):
    monkeypatch.setattr(feedback_issue, "_request", lambda *_args, **_kwargs: None)
    _toon(stub_server, SOME)
    assert _run(fake, host) == 1
    assert fake.requests == []


def test_a_server_with_a_newer_api_is_refused(stub_server, host, fake, capsys):
    _toon(stub_server, SOME)
    stub_server.extra_headers = {"API-Version": "2.0.0"}
    assert _run(fake, host) == 1
    assert "newer CLI" in capsys.readouterr().err


def test_without_an_id_token_no_other_token_is_tried(stub_server, host, fake, capsys, monkeypatch):
    monkeypatch.delenv("ACTIONS_ID_TOKEN_REQUEST_URL")
    monkeypatch.setenv("TOON_ACCESS_TOKEN", "a-member")
    assert _run(fake, host) == 2
    assert "id-token: write" in capsys.readouterr().err
    assert stub_server.requests == []


def test_without_a_github_token_toon_is_not_asked(stub_server, host, fake, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "")
    assert _run(fake, host) == 2
    assert "github-token is empty" in capsys.readouterr().err
    assert stub_server.requests == []


@pytest.mark.parametrize(
    ("answer", "hint"),
    [
        (httpx.Response(403, text="Resource not accessible by integration"), True),
        (httpx.Response(410, text="Issues are disabled"), True),
        (_github_unreachable, False),
    ],
)
def test_a_refusal_by_github_fails_the_run(stub_server, host, fake, capsys, answer, hint):
    _toon(stub_server, SOME)
    fake.on("GET", "/issues", answer)
    assert _run(fake, host) == 1
    assert ("issues: write" in capsys.readouterr().err) is hint


# --- actions/feedback/action.yml ---------------------------------------------

ACTION = Path(__file__).resolve().parents[2] / "actions" / "feedback" / "action.yml"
EXPRESSION = re.compile(r"\$\{\{\s*(.+?)\s*\}\}")


def _run_action(inputs: dict[str, str], *, env: dict[str, str | None], cwd: Path) -> subprocess.CompletedProcess:
    """The shell steps of the action in order, as a runner executes them, up
    to the first that fails."""
    if config.WINDOWS:
        pytest.skip("simulates the action's bash steps")
    definition = yaml.safe_load(ACTION.read_text(encoding="utf-8"))
    values = {"github.action_path": str(ACTION.parent), "github.token": "ghs-token"}
    for name, spec in definition["inputs"].items():
        default = EXPRESSION.sub(lambda match: values[match.group(1)], spec.get("default", ""))
        values[f"inputs.{name}"] = inputs.get(name, default)
    result = None
    for step in definition["runs"]["steps"]:
        if "run" not in step:
            continue
        assert not EXPRESSION.search(step["run"]), "an expression in a script is an injection"
        step_env = {**os.environ, **{k: v for k, v in env.items() if v is not None}}
        for name in [k for k, v in env.items() if v is None]:
            step_env.pop(name, None)
        step_env |= {k: EXPRESSION.sub(lambda m: values[m.group(1)], str(v)) for k, v in step["env"].items()}
        result = subprocess.run(
            ["bash", "-c", step["run"]],
            env=step_env,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if result.returncode != 0:
            break
    return result


def test_the_action_reads_toon_and_opens_the_issue(stub_server, host, isolated_cwd):
    answers = {
        "/oidc-token": [_json_step(200, {"value": "oidc-jwt"})],
        COUNTS_PATH: [_json_step(200, SOME)],
        f"/github/repos/digigilde/website/labels/{LABEL}": [_json_step(200, {})],
    }

    def respond(record):
        if record["path"].startswith("/github/repos/digigilde/website/issues"):
            return _json_step(200, [] if record["method"] == "GET" else {"number": 5, "labels": [{"name": LABEL}]})(record)
        return _sequence_responder(answers)(record)

    stub_server.responder = respond
    result = _run_action(
        {"host": host, "site": SITE, "site-id": SITE_ID, "show-site": "false"},
        env={"GITHUB_API_URL": f"{host}/github", "FORGEJO_ACTIONS": None},
        cwd=isolated_cwd,
    )

    assert result.returncode == 0, result.stderr
    assert "Opened issue #5." in result.stdout
    [created] = [r for r in stub_server.requests if r["method"] == "POST"]
    assert created["headers"]["Authorization"] == "Bearer ghs-token"
    assert b"aurora" not in created["body"]
    [oidc] = [r for r in stub_server.requests if r["path"].startswith("/oidc-token")]
    assert _audience(oidc) == f"{host}/-/sites/{SITE_ID}"


@pytest.mark.parametrize(
    ("inputs", "env", "message"),
    [
        ({}, {"FORGEJO_ACTIONS": "true"}, "GitHub Actions only"),
        ({"show-site": "nee"}, {"FORGEJO_ACTIONS": None}, "show-site must be"),
        ({}, {"FORGEJO_ACTIONS": None, "ACTIONS_ID_TOKEN_REQUEST_URL": None}, "id-token: write"),
    ],
)
def test_the_action_stops_before_it_asks_toon_anything(stub_server, host, isolated_cwd, inputs, env, message):
    result = _run_action({"host": host, "site": SITE, **inputs}, env=env, cwd=isolated_cwd)
    assert result.returncode == 2
    assert message in result.stderr
    assert stub_server.requests == []


def test_the_action_pins_what_it_uses_and_leaves_the_variables_of_the_job_alone():
    definition = yaml.safe_load(ACTION.read_text(encoding="utf-8"))
    steps = definition["runs"]["steps"]
    uses = [step["uses"] for step in steps if "uses" in step]
    assert uses
    for reference in uses:
        assert re.fullmatch(r"[0-9a-f]{40}", reference.split("@")[1]), reference
    for step in steps:
        assert not {"TOON_HOST", "TOON_SITE_ID", "TOON_ACCESS_TOKEN"} & set(step.get("env", {})), step["name"]
    # -P keeps a toon_cli/ in the caller's checkout from running instead.
    assert "python -P -m toon_cli.feedback_issue" in steps[-1]["run"]


def test_the_action_runs_only_what_the_lock_file_names_next_to_the_tokens():
    steps = yaml.safe_load(ACTION.read_text(encoding="utf-8"))["runs"]["steps"]
    [install] = [step for step in steps if "uses" in step]
    assert install["with"] == {"version": "latest-known", "require-checksums": "true", "enable-cache": "false"}
    assert "uv run --locked --no-dev " in steps[-1]["run"]


def test_the_workflow_in_the_docs_uses_inputs_and_permissions_the_action_has():
    docs = (ACTION.parents[2] / "docs" / "publishing.md").read_text(encoding="utf-8")
    [example] = [
        yaml.safe_load(block) for block in re.findall(r"```yaml\n(.*?)```", docs, re.DOTALL) if "actions/feedback@" in block
    ]
    job = example["jobs"]["issue"]
    declared = yaml.safe_load(ACTION.read_text(encoding="utf-8"))["inputs"]
    assert set(job["steps"][0]["with"]) <= set(declared)
    assert job["permissions"] == {"id-token": "write", "issues": "write"}
    # The CLI's timeout is per read, so a host that trickles its answer is cut off here.
    assert job["timeout-minutes"] == 5


def test_the_skill_carries_the_workflow_of_the_docs():
    root = ACTION.parents[2]
    docs, skill = (
        [
            block
            for block in re.findall(r"```yaml\n(.*?)```", (root / name).read_text(encoding="utf-8"), re.DOTALL)
            if "actions/feedback@" in block
        ]
        for name in ("docs/publishing.md", "plugin/skills/toon-feedback/references/github-issue.md")
    )
    assert len(docs) == 1
    assert skill == docs


def test_both_actions_install_the_same_uv():
    pins = {
        re.search(r"astral-sh/setup-uv@\S+", (ACTION.parents[1] / name / "action.yml").read_text()).group()
        for name in ("publish", "feedback")
    }
    assert len(pins) == 1

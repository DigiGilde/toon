"""Keeps one issue in the repository of a site up to date with how much
feedback on that site is open, for the feedback action.

Not a `toon` subcommand: actions/feedback runs it as `python -P -m
toon_cli.feedback_issue`, with the runner's GITHUB_* variables in the
environment. It asks Toon for the counts with the CI ID token of the job and
writes the issue with the job's own GitHub token.

Usage:
    python -m toon_cli.feedback_issue --site <group/site> [--site-id <id>] \
        [--host <host>] [--hide-site]
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from toon_cli.common import IncompatibleServer, UsageError, _split_site
from toon_cli.github import GitHub, GitHubError, is_ours, make_client
from toon_cli.hosts import HOST_HELP, _setup
from toon_cli.output import _clean, _print_problem_detail
from toon_cli.publish import _site_id
from toon_cli.session import _fetch_oidc_token
from toon_cli.transport import RETRY_ANY_TRANSPORT, _problem_data, _request

LABEL = "toon-feedback"
LABEL_COLOR = "007bc7"
LABEL_DESCRIPTION = "Open feedback on a Toon site, kept up to date by a workflow"
# GitHub refuses a body over 65536 characters; past this many rows the rest
# is one number.
MAX_PREVIEW_ROWS = 100
KEPT_BY_A_WORKFLOW = (
    "A workflow in this repository keeps this issue up to date: it closes the issue once everything is resolved "
    f"and opens it again while feedback is open. It finds the issue by the label `{LABEL}`, so leave that on."
)
PULL_REQUEST_REF_RE = re.compile(r"pr-([1-9][0-9]{0,9})")


class UnexpectedAnswer(Exception):
    """Toon answered something that is not the counts."""


@dataclass(frozen=True)
class Open:
    new: int
    seen: int

    @property
    def total(self) -> int:
        return self.new + self.seen


@dataclass(frozen=True)
class Counts:
    live: Open
    # Pull request number and count, in the order of the server.
    previews: list[tuple[int, Open]]
    other_previews: Open

    @property
    def total(self) -> int:
        return self.live.total + sum(count.total for _, count in self.previews) + self.other_previews.total


def _parse_open(data: object) -> Open:
    if not isinstance(data, dict):
        raise UnexpectedAnswer
    numbers = (data.get("new"), data.get("seen"))
    # type(), not isinstance: a bool is an int in Python.
    if any(type(number) is not int or number < 0 for number in numbers):
        raise UnexpectedAnswer
    return Open(*numbers)


def parse_counts(data: dict) -> Counts:
    """The server's answer, or an UnexpectedAnswer: whatever is not a number or a
    pull request ref never reaches the issue."""
    previews = data.get("previews")
    if not isinstance(previews, list):
        raise UnexpectedAnswer
    parsed = []
    for preview in previews:
        count = _parse_open(preview)
        match = PULL_REQUEST_REF_RE.fullmatch(str(preview.get("ref")))
        if match is None:
            raise UnexpectedAnswer
        parsed.append((int(match.group(1)), count))
    return Counts(_parse_open(data.get("live")), parsed, _parse_open(data.get("otherPreviews")))


def fetch_counts(host: str, group: str, site: str, site_id: str | None, *, hide_site: bool) -> Counts | None:
    """The counts, or None once the reason there are none is printed."""

    def authorization() -> dict[str, str]:
        token = _fetch_oidc_token(host, site_id)
        if token is None:
            raise UsageError("no OIDC token available: set 'permissions: id-token: write' on the job")
        return {"Authorization": f"Bearer {token}"}

    response = _request(
        host,
        "GET",
        f"{host}/-/api/v1/sites/{group}/{site}/feedback-counts",
        headers=authorization(),
        timeout=30.0,
        retry_on=RETRY_ANY_TRANSPORT,
        # The server takes an ID token once, and the first try may have
        # reached it.
        retry_headers=authorization,
    )
    if response is None:
        return None
    if response.status_code != 200:
        if hide_site:
            # The detail can name the address of the site, and the log of a
            # public repository is public.
            code = _clean(str(_problem_data(response).get("code") or "no code"), 100)
            print(f"Error: Toon answered {response.status_code} ({code})", file=sys.stderr)
        else:
            _print_problem_detail(response)
        return None
    try:
        return parse_counts(_problem_data(response))
    except UnexpectedAnswer:
        print("Error: unexpected answer from Toon", file=sys.stderr)
        return None


def _marker(identity: str) -> str:
    # A hash, so an issue without the name of the site does not carry its id.
    return f"<!-- toon-feedback {hashlib.sha256(identity.encode()).hexdigest()[:32]} -->"


def markers(host: str, site: str, site_id: str | None) -> list[str]:
    """The first lines this site's issue can have, the best one first. By id
    the issue survives a rename; the address comes second, for an issue from
    before the workflow named the id. The host is part of the address: two
    instances can have a site at the same one."""
    by_address = _marker(f"{host}/{site}")
    return [_marker(site_id), by_address] if site_id else [by_address]


def _items(number: int) -> str:
    return f"{number} open feedback item{'' if number == 1 else 's'}"


def make_title(site: str | None) -> str:
    return f"Feedback on Toon: {site}" if site else "Feedback on Toon"


def make_body(marker: str, counts: Counts, host: str, site: str | None, today: str) -> str:
    """The issue text. Without a site nothing in it says which site it is."""

    def row(label: str, count: Open, query: str = "", suffix: str = "") -> str:
        where = f"[{label}]({host}/{site}/feedback{query})" if site else label
        return f"| {where}{suffix} | {count.new} | {count.seen} |"

    shown, folded = counts.previews[:MAX_PREVIEW_ROWS], counts.previews[MAX_PREVIEW_ROWS:]
    others = Open(
        counts.other_previews.new + sum(count.new for _, count in folded),
        counts.other_previews.seen + sum(count.seen for _, count in folded),
    )
    rows = [row("Live site", counts.live, "?target=live")] if counts.live.total else []
    rows += [
        row(f"Preview pr-{number}", count, f"?target=preview&ref=pr-{number}", f" (#{number})")
        for number, count in shown
        if count.total
    ]
    if others.total:
        rows.append(row("Other previews", others))

    if rows:
        verb = "waits" if counts.total == 1 else "wait"
        status = "\n".join(
            [f"{_items(counts.total)} {verb} in Toon.", "", "| Where | New | Seen |", "|---|---:|---:|", *rows]
        )
    else:
        status = "No open feedback."
    where = f"[Toon]({host}/{site}/feedback)" if site else f"[Toon]({host})"
    return "\n\n".join(
        [
            marker,
            status,
            f"Read and resolve the feedback in {where}. This issue holds numbers only.",
            KEPT_BY_A_WORKFLOW,
            f"Checked on {today} (UTC).",
        ]
    )


def _first_line(body: str) -> str:
    return body.splitlines()[0].strip() if body else ""


def find_issue(github: GitHub, wanted: list[str]) -> dict | None:
    """This site's issue: the one with the best marker, then an open one, then
    the newest. An issue by address is taken over only while there is none by
    id, or a second workflow without the id would lose its issue every run."""
    found = [
        (-wanted.index(marker), issue["state"] == "open", issue["number"], issue)
        for issue in github.pages("/issues", {"labels": LABEL, "state": "all"})
        # GitHub lists pull requests as issues too.
        if "pull_request" not in issue
        and (marker := _first_line(issue.get("body") or "")) in wanted
        and is_ours(github, issue)
    ]
    return max(found, key=lambda one: one[:3])[3] if found else None


def _ensure_label(github: GitHub) -> None:
    try:
        github.request("GET", f"/labels/{LABEL}")
    except GitHubError as error:
        if error.status != 404:
            raise
        github.request(
            "POST", "/labels", json={"name": LABEL, "color": LABEL_COLOR, "description": LABEL_DESCRIPTION}
        )


def _same_text(one: str, other: str) -> bool:
    return one.replace("\r\n", "\n").strip() == other.replace("\r\n", "\n").strip()


def sync_issue(github: GitHub, wanted: list[str], title: str, body: str, *, is_open: bool) -> str:
    """Brings the issue in line and says what happened, for the log."""
    issue = find_issue(github, wanted)
    if issue is None:
        if not is_open:
            return "Nothing to report, and no issue to close."
        _ensure_label(github)
        created = github.request("POST", "/issues", json={"title": title, "body": body, "labels": [LABEL]}).json()
        if LABEL not in [label["name"] for label in created["labels"]]:
            # GitHub drops the label without an error when the token may not
            # set it. No later run would find this issue, and each would open
            # another.
            github.request(
                "PATCH", f"/issues/{created['number']}", json={"state": "closed", "state_reason": "not_planned"}
            )
            raise GitHubError(f"GitHub left the label {LABEL} off the issue: the token may not set labels")
        return f"Opened issue #{created['number']}."
    was_open = issue["state"] == "open"
    if not was_open and not is_open:
        return f"Nothing to report, and issue #{issue['number']} is closed."
    changes: dict[str, str] = {}
    if issue.get("title") != title:
        changes["title"] = title
    if not _same_text(issue.get("body") or "", body):
        changes["body"] = body
    if was_open and not is_open:
        changes |= {"state": "closed", "state_reason": "completed"}
    elif is_open and not was_open:
        changes |= {"state": "open"}
    if not changes:
        return f"Issue #{issue['number']} is up to date."
    github.request("PATCH", f"/issues/{issue['number']}", json=changes)
    done = {"closed": "Closed", "open": "Reopened"}.get(changes.get("state", ""), "Updated")
    return f"{done} issue #{issue['number']}."


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m toon_cli.feedback_issue")
    parser.add_argument("--site", required=True)
    parser.add_argument("--site-id")
    parser.add_argument("--host", help=HOST_HELP)
    parser.add_argument("--hide-site", action="store_true")
    return parser


def _sync(args: argparse.Namespace, transport: httpx.BaseTransport | None) -> int:
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise UsageError("github-token is empty")
    host = _setup(args)
    site_id = _site_id(args)
    try:
        group, slug = _split_site(args.site)
    except UsageError:
        if args.hide_site:
            # The message quotes a part of the value, and a runner masks a
            # secret only as a whole.
            raise UsageError("site must have the form 'group/site', in lowercase and without spaces") from None
        raise
    if args.hide_site and site_id is None:
        # The hash of an address can be guessed back to that address.
        raise UsageError("hiding the site needs its site id")
    counts = fetch_counts(host, group, slug, site_id, hide_site=args.hide_site)
    if counts is None:
        return 1
    print(f"{_items(counts.total)}.")
    site = f"{group}/{slug}"
    shown = None if args.hide_site else site
    wanted = markers(host, site, site_id)
    body = make_body(wanted[0], counts, host, shown, datetime.now(UTC).date().isoformat())
    github = GitHub(make_client(token, transport), os.environ["GITHUB_REPOSITORY"])
    print(sync_issue(github, wanted, make_title(shown), body, is_open=counts.total > 0))
    return 0


def run(argv: list[str], transport: httpx.BaseTransport | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return _sync(args, transport)
    except UsageError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except IncompatibleServer as error:
        print(f"Error: {error}", file=sys.stderr)
    except GitHubError as error:
        print(f"Error: {error}", file=sys.stderr)
        if error.status in (403, 404, 410):
            print(
                "The job needs 'issues: write' in its permissions, and the repository needs issues turned on.",
                file=sys.stderr,
            )
    return 1


if __name__ == "__main__":  # pragma: no cover - entry point guard, exercised through the action
    sys.exit(run(sys.argv[1:]))

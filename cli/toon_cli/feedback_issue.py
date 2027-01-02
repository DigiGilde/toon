"""Keeps one issue in the repository of a site up to date with how much
feedback on that site is open, and on request a comment on each pull request
with open feedback on its preview, for the feedback action.

Not a `toon` subcommand: actions/feedback runs it as `python -P -m
toon_cli.feedback_issue`, with the runner's GITHUB_* variables in the
environment. It asks Toon for the counts with the CI ID token of the job and
writes to GitHub with the job's own token.

Usage:
    python -m toon_cli.feedback_issue --site <group/site> [--site-id <id>] \
        [--host <host>] [--hide-site] [--comment-on-pr]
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
COMMENT_HEADING = "### Feedback on Toon preview "
COMMENT_LINK_RE = re.compile(r"\[Toon\]\([^()\s]*#toon-feedback-([0-9a-f]{32})-(open|resolved)\)")
# The last line of a comment from before its link said this.
OLD_COMMENT_MARKER_RE = re.compile(r"<!-- toon-feedback ([0-9a-f]{32}) (open|resolved) -->")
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


def _digest(identity: str) -> str:
    # A hash, so an issue without the name of the site does not carry its id.
    return hashlib.sha256(identity.encode()).hexdigest()[:32]


def digests(host: str, site: str, site_id: str | None) -> list[str]:
    """What this site's issue and comments can be found by, the best one
    first. By id they survive a rename; the address comes second, for those
    from before the workflow named the id. The host is part of the address:
    two instances can have a site at the same one."""
    by_address = _digest(f"{host}/{site}")
    return [_digest(site_id), by_address] if site_id else [by_address]


def issue_marker(digest: str) -> str:
    """The first line of the issue."""
    return f"<!-- toon-feedback {digest} -->"


def _items(number: int) -> str:
    return f"{number} open feedback item{'' if number == 1 else 's'}"


def _items_wait(number: int) -> str:
    return f"{_items(number)} {'waits' if number == 1 else 'wait'}"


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
        status = "\n".join(
            [f"{_items_wait(counts.total)} in Toon.", "", "| Where | New | Seen |", "|---|---:|---:|", *rows]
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


def make_comment(digest: str, number: int, count: Open, host: str, site: str | None) -> str:
    """The comment on one pull request. The fragment of its link says which
    site it is for and whether feedback is open: Mattermost posts a new
    comment as it is, and would show an HTML comment."""
    ref = f"pr-{number}"
    page = f"{host}/{site}/feedback?target=preview&ref={ref}" if site else f"{host}/"
    where = f"[Toon]({page}#toon-feedback-{digest}-{'open' if count.total else 'resolved'})"
    if count.total:
        status = f"{_items_wait(count.total)} in {where}: {count.new} new, {count.seen} seen."
    else:
        status = f"No open feedback in {where}."
    return "\n\n".join(
        [
            f"{COMMENT_HEADING}`{ref}`{f' of {site}' if site else ''}",
            status,
            "A workflow in this repository updates these numbers on a schedule.",
        ]
    )


def _first_line(body: str) -> str:
    return body.splitlines()[0].strip() if body else ""


def find_issue(github: GitHub, labelled: list[dict], wanted: list[str]) -> dict | None:
    """This site's issue among those with the label: the one with the best
    marker, then an open one, then the newest. An issue by address is taken
    over only while there is none by id, or a second workflow without the id
    would lose its issue every run."""
    found = [
        (-wanted.index(marker), issue["state"] == "open", issue["number"], issue)
        for issue in labelled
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


def sync_issue(
    github: GitHub, labelled: list[dict], wanted: list[str], title: str, body: str, *, is_open: bool
) -> str:
    """Brings the issue in line and says what happened, for the log."""
    issue = find_issue(github, labelled, wanted)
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


def _feedback_comments(github: GitHub, number: int) -> list[tuple[str, bool, dict]]:
    """Digest, whether it says feedback is open, and the comment itself, for
    every site that reports on this pull request."""
    found = []
    for comment in github.pages(f"/issues/{number}/comments", {}):
        body = comment.get("body") or ""
        if not body.startswith(COMMENT_HEADING):
            continue
        match = COMMENT_LINK_RE.search(body) or OLD_COMMENT_MARKER_RE.fullmatch(body.splitlines()[-1].strip())
        if match and is_ours(github, comment):
            found.append((match.group(1), match.group(2) == "open", comment))
    return found


def _sync_comment(
    github: GitHub, number: int, wanted: list[str], body: str, *, is_open: bool, may_add: bool, has_label: bool
) -> None:
    comments = _feedback_comments(github, number)
    own = min((one for one in comments if one[0] in wanted), key=lambda one: wanted.index(one[0]), default=None)
    if not has_label:
        # Before the comment: without the label no later run settles it.
        github.request("POST", f"/issues/{number}/labels", json={"labels": [LABEL]})
    if own is not None and not _same_text(own[2]["body"], body):
        github.request("PATCH", f"/issues/comments/{own[2]['id']}", json={"body": body})
        print(f"Updated the comment on #{number}.")
    elif own is None and is_open and may_add:
        github.request("POST", f"/issues/{number}/comments", json={"body": body})
        print(f"Commented on #{number}.")
    if not is_open and not any(other_open for digest, other_open, _ in comments if digest not in wanted):
        try:
            github.request("DELETE", f"/issues/{number}/labels/{LABEL}")
        except GitHubError as error:
            # Somebody took it off since the list was read.
            if error.status != 404:
                raise


def sync_comments(
    github: GitHub, labelled: list[dict], wanted: list[str], counts: Counts, host: str, site: str | None
) -> None:
    """Brings the comments in line with the counts. Toon leaves out a preview
    without open feedback, so the label on a pull request is what says that
    its comment still has to be settled."""
    waiting = {number: count for number, count in counts.previews if count.total}
    marked = {item["number"] for item in labelled if "pull_request" in item}
    # Also keeps a preview named after an issue, or after nothing, from
    # getting a comment there. A locked conversation gets none either.
    pulls = github.pages("/pulls", {"state": "open"}) if waiting else ()
    commentable = {pull["number"] for pull in pulls if not pull["locked"]}
    refused = []
    for number in sorted((waiting.keys() & commentable) | marked, reverse=True):
        count = waiting.get(number, Open(0, 0))
        try:
            _sync_comment(
                github,
                number,
                wanted,
                make_comment(wanted[0], number, count, host, site),
                is_open=count.total > 0,
                may_add=number in commentable,
                has_label=number in marked,
            )
        except GitHubError as error:
            if error.status is None or error.rate_limited:
                # The next pull request would meet the same.
                raise
            print(f"Error on #{number}: {error}", file=sys.stderr)
            refused.append(error)
    if refused:
        raise GitHubError(f"{len(refused)} pull request(s) could not be updated", refused[0].status)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m toon_cli.feedback_issue")
    parser.add_argument("--site", required=True)
    parser.add_argument("--site-id")
    parser.add_argument("--host", help=HOST_HELP)
    parser.add_argument("--hide-site", action="store_true")
    parser.add_argument("--comment-on-pr", action="store_true")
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
    wanted = digests(host, site, site_id)
    markers = [issue_marker(digest) for digest in wanted]
    body = make_body(markers[0], counts, host, shown, datetime.now(UTC).date().isoformat())
    github = GitHub(make_client(token, transport), os.environ["GITHUB_REPOSITORY"])
    # Pull requests are in this list too.
    labelled = list(github.pages("/issues", {"labels": LABEL, "state": "all"}))
    print(sync_issue(github, labelled, markers, make_title(shown), body, is_open=counts.total > 0))
    if args.comment_on_pr:
        sync_comments(github, labelled, wanted, counts, host, shown)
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
        if error.rate_limited:
            print("The next run picks up where this one stopped.", file=sys.stderr)
        elif error.status in (403, 404, 410):
            print(
                "The job needs 'issues: write' in its permissions, and the repository needs issues turned on.",
                file=sys.stderr,
            )
            if args.comment_on_pr:
                print("For comment-on-pr the job needs 'pull-requests: write' as well.", file=sys.stderr)
    return 1


if __name__ == "__main__":  # pragma: no cover - entry point guard, exercised through the action
    sys.exit(run(sys.argv[1:]))

# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml>=6,<7"]
# ///
"""Turns `.trivyignore.yaml` into filters for pip-audit and npm audit.

Trivy reads that file itself. pip-audit only has `--ignore-vuln` and npm audit
has no ignore mechanism at all, so both are wired up from here against the same
list, and there is one place where an accepted finding is written down.

`npm-fix` goes one step further for the daily scan (scan.yml): it moves the
packages with an open advisory to a version without it, in the lockfile alone.
Dependabot cannot do that for a package only another package asks for once an
entry under `overrides` is involved, and neither can `npm audit fix`.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import textwrap
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, NamedTuple

import yaml

IGNORE_FILE = Path(__file__).resolve().parents[1] / ".trivyignore.yaml"

#: The identifier namespaces the scanners in this repo emit. Trivy accepts
#: anything here, so a typo would silently mute nothing at all.
ADVISORY_ID = re.compile(r"^(CVE-\d{4}-\d{4,}|GHSA(-[a-z0-9]{4}){3}|PYSEC-\d{4}-\d+)$")

GHSA_IN_URL = re.compile(r"(GHSA(-[a-z0-9]{4}){3})")


def read_ignore_list(path: Path) -> list[dict[str, Any]]:
    content = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = list(content.get("vulnerabilities") or [])
    for entry in entries:
        if not ADVISORY_ID.match(str(entry.get("id", ""))):
            raise ValueError(f"{path.name}: {entry.get('id')!r} is not an advisory id")
        # ValueError, not TypeError: all three checks report the same thing,
        # a line in the ignore file that cannot be used.
        if not isinstance(entry.get("expired_at"), date):
            raise ValueError(f"{path.name}: {entry['id']} has no date in expired_at")
        if not str(entry.get("statement", "")).strip():
            raise ValueError(f"{path.name}: {entry['id']} has no statement")
    return entries


def valid_ids(entries: list[dict[str, Any]], today: date) -> list[str]:
    """The ids that still count today, in file order.

    `expired_at` is the first day an entry no longer counts, the way trivy
    reads the same field: it drops a rule once the date is before now.
    """
    return [entry["id"] for entry in entries if entry["expired_at"] > today]


def open_npm_advisories(report: dict[str, Any], ignored: set[str]) -> list[str]:
    """The advisories in an `npm audit --json` report that are not on the list.

    npm repeats a finding under every package it reaches: `via` holds either the
    name of the next package in the chain (a string, no identifier) or the
    advisory itself, so the same GHSA comes back once per affected package.
    """
    found: set[str] = set()
    for package in (report.get("vulnerabilities") or {}).values():
        for via in package.get("via") or []:
            if not isinstance(via, dict):
                continue
            match = GHSA_IN_URL.search(via.get("url") or "")
            if match:
                found.add(match.group(1))
    return sorted(found - ignored)


def audit(project: Path) -> dict[str, Any]:
    """The `npm audit --json` report on the lockfile in `project`.

    npm exits 1 on a finding and on a failure alike; only the first comes with
    a list, and a registry that does not answer must not pass for a clean one.
    """
    result = subprocess.run(["npm", "audit", "--json"], cwd=project, capture_output=True, text=True)  # noqa: S607
    report = json.loads(result.stdout or "{}")
    if "vulnerabilities" not in report:
        raise RuntimeError(f"npm audit gave no report: {result.stdout}{result.stderr}")
    return report


class Fix(NamedTuple):
    package: str
    before: list[str]
    after: list[str]
    advisories: list[str]
    development: bool


def _entries(lock: dict[str, Any], package: str) -> list[dict[str, Any]]:
    return [entry for path, entry in lock["packages"].items() if path.endswith(f"node_modules/{package}")]


def _versions(lock: dict[str, Any], package: str) -> list[str]:
    return sorted({entry["version"] for entry in _entries(lock, package) if "version" in entry})


def npm_fix(project: Path, ignored: set[str], covered: set[str]) -> list[Fix]:
    """Moves every package with an open advisory to a version without it.

    Only package-lock.json changes, and only when that closes an advisory and
    opens none: without its entry in the lockfile npm resolves the package
    again, to the newest version the ranges allow. `covered` holds the
    advisories another pull request already closes.
    """
    lockfile = project / "package-lock.json"
    report = audit(project)
    remaining = set(open_npm_advisories(report, ignored))
    start = json.loads(lockfile.read_text(encoding="utf-8"))
    fixes = []
    for package, finding in sorted(report["vulnerabilities"].items()):
        wanted = set(open_npm_advisories({"vulnerabilities": {package: finding}}, ignored | covered))
        if not wanted & remaining:
            continue
        original = lockfile.read_text(encoding="utf-8")
        stripped = json.loads(original)
        for node in finding["nodes"]:
            stripped["packages"].pop(node, None)
        lockfile.write_text(json.dumps(stripped, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        install = ["npm", "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund"]
        resolved = subprocess.run(install, cwd=project, capture_output=True, text=True)  # noqa: S603
        left = set(open_npm_advisories(audit(project), ignored)) if resolved.returncode == 0 else remaining
        if not left < remaining:
            lockfile.write_text(original, encoding="utf-8")
            print(f"{package}: no version without {', '.join(sorted(wanted))} within the ranges.", file=sys.stderr)
            continue
        new = json.loads(lockfile.read_text(encoding="utf-8"))
        development = all(entry.get("dev", False) for entry in _entries(new, package))
        fixes.append(
            Fix(package, _versions(start, package), _versions(new, package), sorted(remaining - left), development)
        )
        remaining = left
    return fixes


def npm_fix_action(project: Path, ignored: set[str], others: list[Path], current: Path | None, output: Path) -> str:
    """`push` when the lockfile now holds a fix worth a pull request, `keep`
    when the open one already closes as much, `close` when there is no fix.

    A package may release daily, so a newer version alone is no reason to
    push: every push runs all of CI again.
    """
    found = set(open_npm_advisories(audit(project), ignored))
    covered = {each for other in others for each in found - set(open_npm_advisories(audit(other), set()))}
    fixes = npm_fix(project, ignored, covered)
    if not fixes:
        return "close"
    closed = {each for fix in fixes for each in fix.advisories}
    if current and not closed & set(open_npm_advisories(audit(current), set())):
        return "keep"
    for fix in fixes:
        print(f"{fix.package}: {', '.join(fix.before)} -> {', '.join(fix.after)}", file=sys.stderr)
    output.mkdir(parents=True, exist_ok=True)
    (output / "message.txt").write_text(commit_message(fixes), encoding="utf-8")
    (output / "body.md").write_text(pull_request_body(fixes), encoding="utf-8")
    return "push"


def commit_message(fixes: list[Fix]) -> str:
    title = f"Refresh {', '.join(fix.package for fix in fixes)} in the frontend lock"
    if len(title) > 72:
        title = "Refresh vulnerable packages in the frontend lock"
    advisories = ", ".join(each for fix in fixes for each in fix.advisories)
    text = f"Moves {', '.join(fix.package for fix in fixes)} past the npm audit findings {advisories}."
    return "\n".join([title, "", *textwrap.wrap(text, 72, break_on_hyphens=False)]) + "\n"


def pull_request_body(fixes: list[Fix]) -> str:
    lines = [
        "The daily scan found a vulnerability in the frontend lockfile that a newer version fixes. "
        "This pull request moves the lockfile to it and changes nothing else.",
        "",
        "| Package | From | To | Advisory |",
        "|---|---|---|---|",
    ]
    for fix in fixes:
        links = ", ".join(f"[{each}](https://github.com/advisories/{each})" for each in fix.advisories)
        lines.append(f"| {fix.package} | {', '.join(fix.before)} | {', '.join(fix.after)} | {links} |")
    lines.append("")
    shipped = [fix.package for fix in fixes if not fix.development]
    if shipped:
        lines.append(
            f"The lockfile does not mark {', '.join(shipped)} as development only. "
            "If it ends up in the admin's bundle, push a `security` fragment to this branch."
        )
    else:
        lines.append("No changelog entry: a lockfile refresh of development tooling, nothing in the image changes")
    lines += [
        "",
        "The scan keeps this pull request current every day, and closes it once nothing is left to fix. "
        "After someone else pushes to the branch the scan leaves it alone.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Filters based on .trivyignore.yaml")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("ids", help="print the ignore ids that still count, one per line")
    npm = commands.add_parser("npm-audit", help="filter a report from npm audit --json")
    npm.add_argument("report", type=Path)
    fix = commands.add_parser("npm-fix", help="move vulnerable packages in a lockfile to a fixed version")
    fix.add_argument("project", type=Path, help="directory of the package-lock.json to change")
    fix.add_argument("--output", type=Path, required=True, help="directory for the commit message and the description")
    fix.add_argument(
        "--covered-by",
        type=Path,
        action="append",
        default=[],
        help="directory with the lockfile of another pull request",
    )
    fix.add_argument("--current", type=Path, help="directory with the lockfile of the scan's own open pull request")
    args = parser.parse_args(argv)

    ids = valid_ids(read_ignore_list(IGNORE_FILE), datetime.now(UTC).date())

    if args.command == "ids":
        # Line by line, not through join: an empty list has to produce nothing
        # at all, because the caller reads this in a bash loop.
        for advisory in ids:
            print(advisory)
        return 0

    if args.command == "npm-fix":
        print(f"action={npm_fix_action(args.project, set(ids), args.covered_by, args.current, args.output)}")
        return 0

    report = json.loads(args.report.read_text(encoding="utf-8"))
    remaining = open_npm_advisories(report, set(ids))
    if not remaining:
        print("npm audit: no vulnerabilities outside the ignore list.")
        return 0
    for advisory in remaining:
        print(f"npm audit: https://github.com/advisories/{advisory}", file=sys.stderr)
    return 1


if __name__ == "__main__":  # pragma: no cover - the script entry; main() is tested directly
    raise SystemExit(main())

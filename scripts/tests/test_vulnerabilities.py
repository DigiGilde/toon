"""The ignore list for the vulnerability scans (.trivyignore.yaml).

An ignore list that is written wrongly mutes nothing, and you only notice that
once a real finding slips through. So the script reads it strictly, and this
test pins that down.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from datetime import date
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
IGNORE_FILE = ROOT / ".trivyignore.yaml"
SCRIPT = ROOT / "scripts" / "vulnerabilities.py"


def _module():
    spec = importlib.util.spec_from_file_location("vulnerabilities", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["vulnerabilities"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script():
    return _module()


class TestTheIgnoreList:
    def test_every_entry_has_an_id_a_date_and_a_reason(self, script) -> None:
        entries = script.read_ignore_list(IGNORE_FILE)

        for entry in entries:
            assert script.ADVISORY_ID.match(entry["id"]), entry["id"]
            assert isinstance(entry["expired_at"], date)
            assert entry["statement"].strip()

    def test_a_typo_in_an_id_is_refused_rather_than_silently_muting_nothing(
        self, script, tmp_path: Path
    ) -> None:
        bogus = tmp_path / "bogus.yaml"
        bogus.write_text(
            yaml.safe_dump(
                {"vulnerabilities": [{"id": "CVE-fout", "expired_at": date(2030, 1, 1), "statement": "x"}]}
            ),
            encoding="utf-8",
        )

        with pytest.raises(ValueError, match="advisory id"):
            script.read_ignore_list(bogus)

    def test_an_entry_stops_counting_on_its_own_date(self, script, tmp_path: Path) -> None:
        """The date is the point at which the finding comes back by itself, so
        that an accepted risk does not quietly stay forever."""
        listed = tmp_path / "listed.yaml"
        listed.write_text(
            yaml.safe_dump(
                {
                    "vulnerabilities": [
                        {"id": "CVE-2026-0001", "expired_at": date(2026, 11, 1), "statement": "x"},
                        {"id": "GHSA-aaaa-bbbb-cccc", "expired_at": date(2026, 12, 1), "statement": "y"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        entries = script.read_ignore_list(listed)

        assert script.valid_ids(entries, date(2026, 10, 31)) == ["CVE-2026-0001", "GHSA-aaaa-bbbb-cccc"]
        assert script.valid_ids(entries, date(2026, 11, 1)) == ["GHSA-aaaa-bbbb-cccc"]
        assert script.valid_ids(entries, date(2026, 12, 1)) == []

    def test_an_empty_list_mutes_nothing(self, script, tmp_path: Path) -> None:
        """Once every accepted finding is fixed the file says `vulnerabilities: []`."""
        empty = tmp_path / "empty.yaml"
        empty.write_text("vulnerabilities: []\n", encoding="utf-8")

        assert script.read_ignore_list(empty) == []


class TestNpmAudit:
    def test_an_advisory_on_the_list_does_not_fail_the_scan(self, script) -> None:
        report = {
            "vulnerabilities": {
                "@vitest/mocker": {
                    "via": [
                        {"url": "https://github.com/advisories/GHSA-82fw-gwwq-j7x9"},
                    ]
                }
            }
        }

        assert script.open_npm_advisories(report, {"GHSA-82fw-gwwq-j7x9"}) == []

    def test_the_same_advisory_under_three_packages_counts_once(self, script) -> None:
        """npm repeats a finding under every package that reaches it; there `via`
        sometimes carries only a package name as a string."""
        report = {
            "vulnerabilities": {
                "a": {"via": [{"url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc"}]},
                "b": {"via": ["a"]},
                "c": {"via": [{"url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc"}]},
            }
        }

        assert script.open_npm_advisories(report, set()) == ["GHSA-aaaa-bbbb-cccc"]

    def test_a_via_without_an_advisory_url_is_no_finding(self, script) -> None:
        report = {"vulnerabilities": {"a": {"via": [{"url": "https://example.org/not-an-advisory"}, {}]}}}
        assert script.open_npm_advisories(report, set()) == []


def _ignore_file(tmp_path: Path, entries: list[dict]) -> Path:
    path = tmp_path / "ignore.yaml"
    path.write_text(yaml.safe_dump({"vulnerabilities": entries}), encoding="utf-8")
    return path


class TestRefusals:
    @pytest.mark.parametrize(
        ("entry", "reason"),
        [
            ({"id": "CVE-2026-0001", "expired_at": "2030-01-01x", "statement": "x"}, "has no date in expired_at"),
            ({"id": "CVE-2026-0001", "expired_at": date(2030, 1, 1), "statement": " "}, "has no statement"),
        ],
        ids=["no-date", "no-statement"],
    )
    def test_an_entry_without_a_date_or_a_statement_is_refused(self, script, tmp_path: Path, entry, reason) -> None:
        """A finding is accepted for a reason and for a while; an entry that
        says neither is not an ignore line."""
        with pytest.raises(ValueError, match=reason):
            script.read_ignore_list(_ignore_file(tmp_path, [entry]))


class TestMain:
    @pytest.fixture
    def listed(self, script, tmp_path: Path, monkeypatch) -> None:
        """An ignore list with one entry that still counts and one that ran out."""
        entries = [
            {"id": "GHSA-aaaa-bbbb-cccc", "expired_at": date(2999, 1, 1), "statement": "waiting on upstream"},
            {"id": "CVE-2020-0001", "expired_at": date(2020, 1, 1), "statement": "long gone"},
        ]
        monkeypatch.setattr(script, "IGNORE_FILE", _ignore_file(tmp_path, entries))

    def test_ids_prints_what_still_counts_one_per_line(self, script, listed, capsys) -> None:
        assert script.main(["ids"]) == 0
        assert capsys.readouterr().out == "GHSA-aaaa-bbbb-cccc\n"

    def test_ids_prints_nothing_at_all_for_an_empty_list(self, script, tmp_path: Path, monkeypatch, capsys) -> None:
        """The caller reads this in a bash loop; a blank line would become an
        empty --ignore-vuln."""
        monkeypatch.setattr(script, "IGNORE_FILE", _ignore_file(tmp_path, []))
        assert script.main(["ids"]) == 0
        assert capsys.readouterr().out == ""

    def test_npm_audit_passes_when_every_finding_is_on_the_list(self, script, listed, tmp_path: Path, capsys) -> None:
        report = tmp_path / "report.json"
        findings = {"vulnerabilities": {"a": {"via": [{"url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc"}]}}}
        report.write_text(json.dumps(findings), encoding="utf-8")
        assert script.main(["npm-audit", str(report)]) == 0
        assert capsys.readouterr().out == "npm audit: no vulnerabilities outside the ignore list.\n"

    def test_npm_audit_fails_and_names_what_is_not_on_the_list(self, script, listed, tmp_path: Path, capsys) -> None:
        report = tmp_path / "report.json"
        findings = {
            "vulnerabilities": {
                "a": {"via": [{"url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc"}]},
                "b": {"via": [{"url": "https://github.com/advisories/GHSA-dddd-eeee-ffff"}]},
            }
        }
        report.write_text(json.dumps(findings), encoding="utf-8")
        assert script.main(["npm-audit", str(report)]) == 1
        out, err = capsys.readouterr()
        assert out == ""
        assert err == "npm audit: https://github.com/advisories/GHSA-dddd-eeee-ffff\n"


GHSA_LOW, GHSA_HIGH, GHSA_OLD = "GHSA-aaaa-aaaa-aaaa", "GHSA-bbbb-bbbb-bbbb", "GHSA-cccc-cccc-cccc"

#: An npm that knows which versions have an advisory and which version each
#: package resolves to, from $NPM_WORLD. It reads and writes the lockfile in
#: the working directory, as npm does.
FAKE_NPM = """#!{python}
import json, os, sys
from pathlib import Path
world = json.loads(Path(os.environ["NPM_WORLD"]).read_text())
lockfile = Path("package-lock.json")
lock = json.loads(lockfile.read_text())
if sys.argv[1] == "audit":
    if world.get("down"):
        print(json.dumps({{"error": {{"code": "ENOTFOUND"}}}}))
        sys.exit(1)
    found = {{}}
    for path, entry in lock["packages"].items():
        name = path.rpartition("node_modules/")[2]
        for advisory in world["advisories"].get(name + "@" + entry.get("version", ""), []):
            finding = found.setdefault(name, {{"via": [], "nodes": []}})
            finding["via"].append({{"url": "https://github.com/advisories/" + advisory}})
            finding["nodes"].append(path)
    print(json.dumps({{"vulnerabilities": found}}))
    sys.exit(1 if found else 0)
assert sys.argv[1:] == ["install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund"]
if world.get("broken"):
    sys.exit(1)
for path, entry in world["resolves"].items():
    lock["packages"].setdefault(path, entry)
lockfile.write_text(json.dumps(lock, indent=2) + "\\n")
"""


class TestNpmFix:
    @pytest.fixture
    def npm(self, script, tmp_path: Path, monkeypatch):
        """Sets up what the registry knows, and empties the ignore list."""
        stubs = tmp_path / "bin"
        stubs.mkdir()
        (stubs / "npm").write_text(FAKE_NPM.format(python=sys.executable), encoding="utf-8")
        (stubs / "npm").chmod(0o755)
        world = tmp_path / "world.json"
        monkeypatch.setenv("PATH", f"{stubs}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("NPM_WORLD", str(world))
        monkeypatch.setattr(script, "IGNORE_FILE", _ignore_file(tmp_path, []))
        return lambda **known: world.write_text(json.dumps({"advisories": {}, "resolves": {}, **known}))

    @staticmethod
    def _project(path: Path, **versions: str) -> Path:
        """A project with these development packages in its lockfile."""
        path.mkdir()
        packages = {f"node_modules/{name}": {"version": version, "dev": True} for name, version in versions.items()}
        (path / "package-lock.json").write_text(
            json.dumps({"packages": {"": {}, **packages}}, indent=2) + "\n", encoding="utf-8"
        )
        return path

    @staticmethod
    def _versions(project: Path) -> dict[str, str]:
        lock = json.loads((project / "package-lock.json").read_text(encoding="utf-8"))
        return {path.removeprefix("node_modules/"): e["version"] for path, e in lock["packages"].items() if path}

    def test_a_vulnerable_package_moves_to_the_fixed_version(self, script, npm, tmp_path: Path, capsys) -> None:
        npm(
            advisories={"glob@1.0.0": [GHSA_LOW]},
            resolves={"node_modules/glob": {"version": "1.0.2", "dev": True}},
        )
        project, output = self._project(tmp_path / "beta", glob="1.0.0", vue="3.0.0"), tmp_path / "fix"

        assert script.main(["npm-fix", str(project), "--output", str(output)]) == 0

        out, err = capsys.readouterr()
        assert (out, err) == ("action=push\n", "glob: 1.0.0 -> 1.0.2\n")
        assert self._versions(project) == {"glob": "1.0.2", "vue": "3.0.0"}
        assert (output / "message.txt").read_text(encoding="utf-8") == (
            f"Refresh glob in the frontend lock\n\nMoves glob past the npm audit findings {GHSA_LOW}.\n"
        )
        body = (output / "body.md").read_text(encoding="utf-8")
        assert f"| glob | 1.0.0 | 1.0.2 | [{GHSA_LOW}](https://github.com/advisories/{GHSA_LOW}) |" in body
        assert "\nNo changelog entry: " in body

    def test_a_package_that_may_ship_asks_for_a_fragment(self, script, npm, tmp_path: Path) -> None:
        npm(advisories={"glob@1.0.0": [GHSA_LOW]}, resolves={"node_modules/glob": {"version": "1.0.2"}})
        project, output = self._project(tmp_path / "beta", glob="1.0.0"), tmp_path / "fix"

        assert script.main(["npm-fix", str(project), "--output", str(output)]) == 0

        body = (output / "body.md").read_text(encoding="utf-8")
        assert "does not mark glob as development only" in body
        assert "No changelog entry" not in body

    def test_a_package_without_a_fixed_version_keeps_its_entry(self, script, npm, tmp_path: Path, capsys) -> None:
        """A newer version that is just as vulnerable is no reason for a
        pull request, and a fix for another package still goes through."""
        npm(
            advisories={"glob@1.0.0": [GHSA_LOW], "glob@1.0.2": [GHSA_LOW], "semver@7.0.0": [GHSA_HIGH]},
            resolves={
                "node_modules/glob": {"version": "1.0.2", "dev": True},
                "node_modules/semver": {"version": "7.0.1", "dev": True},
            },
        )
        project = self._project(tmp_path / "beta", glob="1.0.0", semver="7.0.0")

        assert script.main(["npm-fix", str(project), "--output", str(tmp_path / "fix")]) == 0

        out, err = capsys.readouterr()
        assert out == "action=push\n"
        assert f"glob: no version without {GHSA_LOW} within the ranges." in err
        assert self._versions(project) == {"glob": "1.0.0", "semver": "7.0.1"}

    def test_a_version_that_brings_another_advisory_is_no_fix(self, script, npm, tmp_path: Path, capsys) -> None:
        npm(
            advisories={"glob@1.0.0": [GHSA_LOW], "glob@1.0.2": [GHSA_HIGH]},
            resolves={"node_modules/glob": {"version": "1.0.2", "dev": True}},
        )
        project = self._project(tmp_path / "beta", glob="1.0.0")

        assert script.main(["npm-fix", str(project), "--output", str(tmp_path / "fix")]) == 0
        assert capsys.readouterr().out == "action=close\n"
        assert self._versions(project) == {"glob": "1.0.0"}

    def test_a_lockfile_npm_cannot_resolve_stays_as_it_was(self, script, npm, tmp_path: Path, capsys) -> None:
        npm(advisories={"glob@1.0.0": [GHSA_LOW]}, broken=True)
        project = self._project(tmp_path / "beta", glob="1.0.0")

        assert script.main(["npm-fix", str(project), "--output", str(tmp_path / "fix")]) == 0
        assert capsys.readouterr().out == "action=close\n"
        assert self._versions(project) == {"glob": "1.0.0"}

    def test_what_another_pull_request_fixes_is_left_to_that_one(self, script, npm, tmp_path: Path, capsys) -> None:
        npm(
            advisories={"glob@1.0.0": [GHSA_LOW], "semver@7.0.0": [GHSA_HIGH]},
            resolves={
                "node_modules/glob": {"version": "1.0.2", "dev": True},
                "node_modules/semver": {"version": "7.0.1", "dev": True},
            },
        )
        project = self._project(tmp_path / "beta", glob="1.0.0", semver="7.0.0")
        dependabot = self._project(tmp_path / "dependabot", glob="1.0.1", semver="7.0.0")
        fixing = ["npm-fix", str(project), "--output", str(tmp_path / "fix"), "--covered-by", str(dependabot)]

        assert script.main(fixing) == 0
        assert capsys.readouterr().out == "action=push\n"
        assert self._versions(project) == {"glob": "1.0.0", "semver": "7.0.1"}

    @pytest.mark.parametrize(
        ("glob", "action"), [("1.0.1", "keep"), ("0.9.0", "push")], ids=["closes-as-much", "closes-less"]
    )
    def test_the_open_pull_request_is_refreshed_only_when_that_closes_more(
        self, script, npm, tmp_path: Path, capsys, glob, action
    ) -> None:
        """glob may have released again since; that alone starts no CI run."""
        npm(
            advisories={"glob@1.0.0": [GHSA_LOW, GHSA_OLD], "glob@0.9.0": [GHSA_OLD]},
            resolves={"node_modules/glob": {"version": "1.0.2", "dev": True}},
        )
        project = self._project(tmp_path / "beta", glob="1.0.0")
        current, output = self._project(tmp_path / "current", glob=glob), tmp_path / "fix"

        assert script.main(["npm-fix", str(project), "--output", str(output), "--current", str(current)]) == 0
        assert capsys.readouterr().out == f"action={action}\n"
        assert output.exists() is (action == "push")

    def test_nothing_to_fix_closes_and_an_accepted_finding_counts_as_nothing(
        self, script, npm, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        npm(
            advisories={"glob@1.0.0": [GHSA_LOW]},
            resolves={"node_modules/glob": {"version": "1.0.2", "dev": True}},
        )
        accepted = {"id": GHSA_LOW, "expired_at": date(2999, 1, 1), "statement": "waiting on upstream"}
        monkeypatch.setattr(script, "IGNORE_FILE", _ignore_file(tmp_path, [accepted]))
        project = self._project(tmp_path / "beta", glob="1.0.0")

        assert script.main(["npm-fix", str(project), "--output", str(tmp_path / "fix")]) == 0
        assert capsys.readouterr().out == "action=close\n"

    def test_a_registry_that_does_not_answer_is_no_clean_report(self, script, npm, tmp_path: Path) -> None:
        """Read as clean, it would close the pull request with the fix."""
        npm(down=True)
        project = self._project(tmp_path / "beta", glob="1.0.0")
        with pytest.raises(RuntimeError, match="no report"):
            script.main(["npm-fix", str(project), "--output", str(tmp_path / "fix")])

    def test_a_long_list_of_packages_leaves_the_title_short(self, script) -> None:
        fixes = [script.Fix(f"package-{n}", ["1"], ["2"], [GHSA_LOW], True) for n in range(9)]
        title, blank, *text = script.commit_message(fixes).splitlines()
        assert title == "Refresh vulnerable packages in the frontend lock"
        assert blank == ""
        assert all(len(line) <= 72 for line in text)

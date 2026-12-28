"""The steps for a Windows that blocks `toon.exe` (docs/publishing.md §6).

The commands are read from the docs, so what runs here is what a user
pastes. Smart App Control itself is not on in CI: the signature check
stands in for it.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = "git+https://github.com/DigiGilde/toon@beta#subdirectory=cli"


def _setup_block(name: str) -> str:
    text = (REPO_ROOT / name).read_text(encoding="utf-8")
    blocks = [b for b in re.findall(r"```powershell\n(.*?)```", text, re.DOTALL) if "uv venv" in b]
    assert len(blocks) == 1, name
    return blocks[0]


def test_the_docs_and_the_skill_give_the_same_commands():
    assert _setup_block("docs/publishing.md") == _setup_block("plugin/skills/toon-publish/SKILL.md")


@pytest.mark.skipif(sys.platform != "win32", reason="runs PowerShell and cmd")
def test_the_documented_commands_give_a_toon_without_an_exe(tmp_path):
    script = _setup_block("docs/publishing.md")
    for old, new in (
        # The runner has a Python from python.org already, of another version.
        ("py install 3.14\n", ""),
        ("--python 3.14 ", ""),
        (f"toon @ {SOURCE}", f"toon @ {(REPO_ROOT / 'cli').as_uri()}"),
    ):
        assert script.count(old) == 1, old
        script = script.replace(old, new)

    bin_dir = tmp_path / "bin"
    # Without the environment pytest runs in, whose Python uv may have made.
    path = [p for p in os.environ["PATH"].split(os.pathsep) if not p.startswith(sys.prefix)]
    # PSMODULEPATH: the job runs in PowerShell 7, whose modules 5.1 cannot load.
    dropped = {"VIRTUAL_ENV", "UV_PYTHON", "PSMODULEPATH"}
    env = {
        **{k: v for k, v in os.environ.items() if k.upper() not in dropped},
        "LOCALAPPDATA": str(tmp_path / "local"),
        "UV_TOOL_DIR": str(tmp_path / "tools"),
        "UV_TOOL_BIN_DIR": str(bin_dir),
        "PATH": os.pathsep.join([str(bin_dir), *path]),
    }
    # A module of the same name in the current directory must not run.
    work = tmp_path / "work"
    work.mkdir()
    (work / "httpx.py").write_text("raise SystemExit('planted')", encoding="utf-8")

    def run(*command: str) -> str:
        done = subprocess.run(
            command, cwd=work, env=env, capture_output=True, text=True, timeout=300, check=False
        )
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout.strip()

    # Windows PowerShell 5.1, the one every Windows has.
    powershell = ("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command")
    run(*powershell, script + "\nexit $LASTEXITCODE")

    assert os.listdir(bin_dir) == ["toon.cmd"]
    assert run(*powershell, "toon --version").startswith("toon-cli ")
    assert run("cmd", "/c", "toon --version").startswith("toon-cli ")
    python = tmp_path / "local" / "toon-cli" / "Scripts" / "python.exe"
    signature = f"(Get-AuthenticodeSignature '{python}').Status"
    assert run(*powershell, signature) == "Valid"
    scripts = {p.suffix for p in (tmp_path / "local" / "toon-cli" / "Lib").rglob("*")}
    assert not scripts & {".pyd", ".dll"}
    assert shutil.which("toon", path=str(bin_dir))

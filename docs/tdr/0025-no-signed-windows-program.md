# TDR-0025: No signed Windows program, the CLI runs on a signed Python

- Status: Accepted
- Date: 2026-12-28

## Context

Smart App Control on Windows blocks programs that have no valid signature
and that Microsoft's cloud service does not know. uv makes `toon.exe` on
the user's machine at install time, so Toon cannot sign it beforehand. The
Python that uv downloads was unsigned as well (checked in the build of
2026-12-15 of 3.14.11).

The alternative is a signed Windows program of our own, with a
certificate, through SignPath Foundation or as a package in the Microsoft
Store.

## Decision

Toon ships no signed Windows program. Where `toon.exe` is blocked, a script
`toon.cmd` takes its place and starts the CLI as a Python module on the
Python from python.org, which is signed. On Windows, the CLI and its
dependencies are Python code only, so nothing else needs a signature.

The steps are in `docs/publishing.md` §6. The install still comes from the
repository with uv (TDR-0009), but in an environment of its own, because
`uv tool install` always makes `toon.exe` as well.

## Consequences

- No certificate to apply for and no Windows build to make, sign and test
  for every release.
- Affected users install Python and run the setup once, and again to
  update. The skills do this for whoever works through Claude.
- A `.cmd` reads characters such as `&` and `%` in an argument itself. The
  skills start Python directly instead.
- A dependency that ships a compiled file for Windows (`.pyd` or `.dll`)
  can bring the block back.

## Revisit when

- Windows blocks this route too.
- uv makes a launcher on Windows that Smart App Control accepts.
- People without a command line need Toon on Windows. Look at the
  Microsoft Store first: Microsoft signs an MSIX package itself.

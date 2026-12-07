"""Stop API keys and passwords from reaching GitHub.

Run before every push (CI also runs it):

    python scripts/check_secrets.py

It looks at every file git would commit (tracked files plus new files that
are not ignored) and fails if it finds:

* a ``.env`` file (only ``.env.example`` may be committed),
* a filled-in secret setting such as ``RO_ORS_API_KEY=...`` or ``RO_SECRET_KEY=...``,
* text shaped like a known key (Google, GitHub, OpenAI-style, private keys).

Exit code 0 = clean, 1 = something to fix (the file and line are printed,
never the secret itself). Works on Windows, macOS and Linux.

Keywords: API key = secret that identifies your account to a web service;
.env = local settings file, ignored by git; regex = text pattern.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Settings that must stay empty in committed files.
SECRET_SETTINGS = re.compile(r"^\s*(RO_ORS_API_KEY|RO_SECRET_KEY|POSTGRES_PASSWORD)\s*=\s*(\S+)", re.M)
# Shapes of common real keys.
KEY_SHAPES = {
    "Google API key": re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    "GitHub token": re.compile(r"\b(ghp|gho|ghu|ghs|github_pat)_[0-9A-Za-z_]{30,}"),
    "OpenAI-style key": re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "OpenRouteService key": re.compile(r"\b5b3ce3597851110001cf6248[0-9a-f]{32}\b|\beyJvcmciOi[A-Za-z0-9+/=]{40,}"),
}
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".gz", ".zip", ".db", ".sqlite", ".woff", ".woff2"}
ALLOWED_VALUES = {"route"}  # the documented local-only default Postgres password


def files_to_commit() -> list[Path]:
    """Tracked files plus untracked files that .gitignore does not exclude."""
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout
        return [ROOT / line for line in out.splitlines() if line.strip()]
    except (OSError, subprocess.CalledProcessError):
        # Not a git repository yet: fall back to a walk that honours the obvious ignores.
        skip = {".git", ".venv", "venv", "data", "__pycache__", "node_modules", "build", "dist"}
        return [p for p in ROOT.rglob("*") if p.is_file() and not (set(p.relative_to(ROOT).parts) & skip)]


def main() -> int:
    problems: list[str] = []
    for path in files_to_commit():
        rel = path.relative_to(ROOT).as_posix()
        name = path.name
        if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
            problems.append(f"{rel}: a .env file would be committed (it is meant to stay on your PC)")
            continue
        if path.suffix.lower() in SKIP_SUFFIXES or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if rel == "scripts/check_secrets.py":
            continue  # this file contains the patterns themselves
        for m in SECRET_SETTINGS.finditer(text):
            value = m.group(2).strip("\"'")
            if value and not value.startswith(("$", "<", "#")) and value not in ALLOWED_VALUES:
                line = text.count("\n", 0, m.start()) + 1
                problems.append(f"{rel}:{line}: {m.group(1)} has a value; keep it only in .env")
        for label, rx in KEY_SHAPES.items():
            for m in rx.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                problems.append(f"{rel}:{line}: looks like a {label}")
    if problems:
        print("Secret check FAILED - nothing was pushed. Fix these first:")
        for p in problems:
            print("  - " + p)
        print("Move the value into .env (ignored by git), then run the script again.")
        return 1
    print("Secret check passed: no .env file and no API keys in the files to be committed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

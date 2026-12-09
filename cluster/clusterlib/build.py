"""Build the solver subprojects once per machine and remember it in a lock file.

`ensure_built("tjasb", lock_path)` builds (with lib.solvers.build, unchanged) only the authors whose
sources are not recorded in the lock file yet. The record of an author is a fingerprint of its
folder in git (committed tree + uncommitted changes), so after a `git pull` that touches a solver
the next start rebuilds exactly that solver, and an unchanged checkout never rebuilds.
Without git the lock simply means "built once". Failed builds are not recorded and are retried.
A recorded author whose binaries have disappeared is rebuilt too. Delete the lock file to force a full rebuild. The lock is per machine: do not commit it.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shlex
import subprocess
import sys
from pathlib import Path

from lib.paths import ROOT
from lib.solvers import build, locate

_FOLDERS = {"a": "alexb", "j": "juzoou", "s": "sermer", "t": "tribouchet", "b": "tribouchet_boost"}


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def fingerprint(letter: str) -> str:
    """Hash of the contents of the tracked files of the author's folder ("no-git" without git)."""
    files = _git("ls-files", "-z", f"named_subprojects/{_FOLDERS[letter]}")
    if not files:
        return "no-git"
    digest = hashlib.sha1()
    for name in sorted(files.split("\0")):
        if name:
            digest.update(name.encode())
            try:
                digest.update((ROOT / name).read_bytes())
            except OSError:
                digest.update(b"<missing>")
    return digest.hexdigest()[:16]


def _usable(letter: str) -> bool:
    """The built result can be found (the binaries are really there)."""
    try:
        commands = locate(letter)
        for c in commands:      # an absolute executable must really exist (locate() only builds paths)
            exe = shlex.split(c.command, posix=os.name != "nt")[0].strip('"')
            if os.path.isabs(exe) and not os.path.exists(exe):
                return False
        return bool(commands)
    except Exception:
        return False


def _load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data.get("built", {}) if data.get("platform") == platform.platform() else {}


def _why(letter: str, built: dict) -> str:
    if letter not in built:
        return "not built yet"
    return "sources changed" if built[letter] != fingerprint(letter) else "binaries missing"


def ensure_built(letters: str, lock_path: Path, confirm: bool = False) -> list[str]:
    """Build what is not built yet; with `confirm` ask first.

    Returns the letters that are NOT available afterwards: their build failed, or the user declined.
    Without a terminal there is nobody to ask, so it builds without asking.
    """
    built = _load(lock_path)
    todo = "".join(l for l in letters if l in _FOLDERS and (built.get(l) != fingerprint(l) or not _usable(l)))
    if not todo:
        print(f"[build] {letters}: already built ({lock_path.name})", flush=True)
        return []
    if confirm:
        print("[build] needs building:", flush=True)
        for letter in todo:
            print(f"          {_FOLDERS[letter]:<18} {_why(letter, built)}", flush=True)
        if not sys.stdin or not sys.stdin.isatty():
            print("[build] no terminal to ask: building without confirmation", flush=True)
        elif input("[build] build now? [y/N] ").strip().lower() not in ("y", "yes"):
            print("[build] skipped; these will not be available:", ", ".join(_FOLDERS[l] for l in todo), flush=True)
            return list(todo)
    print(f"[build] building {todo} ...", flush=True)
    failed: list[str] = []
    for letter in todo:                         # one author at a time: a broken subproject must not stop the rest
        try:
            failed += build(letter)
        except Exception as exc:
            print(f"[build] {_FOLDERS[letter]}: {exc!r}", flush=True)
            failed.append(letter)
    failed += [l for l in todo if l not in failed and not _usable(l)]     # "built", but nothing to run
    for letter in todo:
        if letter in failed:
            built.pop(letter, None)
        else:
            built[letter] = fingerprint(letter)
    tmp = lock_path.with_name(lock_path.name + ".part")
    tmp.write_text(json.dumps({"platform": platform.platform(), "built": built}, indent=1), encoding="utf-8")
    os.replace(tmp, lock_path)
    if failed:
        print(f"[build] FAILED: {', '.join(_FOLDERS[l] for l in failed)}", flush=True)
    return failed

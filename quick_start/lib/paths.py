"""Locations of everything in the repository.

Resolved from this file's position, not from the working directory, so the
scripts work no matter where they are started from.
"""
import os
from pathlib import Path

QUICK_START = Path(__file__).resolve().parent.parent
ROOT = QUICK_START.parent                      # repository root

NAMED_SUBPROJECTS = ROOT / "named_subprojects"
TESTS = ROOT / "tests"
SOLUTIONS = ROOT / "test_solutions"
TEST_POOL = ROOT / "test_pool"
DEFAULT_TASK = TESTS / "task89x98.txt"


def exe(path: Path | str) -> Path:
    """The path of an executable: '.exe' is appended on Windows only."""
    path = Path(path)
    return path.with_name(path.name + ".exe") if os.name == "nt" else path

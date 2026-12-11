"""Building and locating the solvers (and the booster) of the different authors.

Public: build, locate.

Authors are single letters:
    a alexb   j juzoou   s sermer   t tribouchet   b the booster (tribouchet_boost)
"""
import os
import subprocess

from .paths import NAMED_SUBPROJECTS, ROOT, exe
from .run_process import Command, run

__all__ = ["build", "locate"]

PYTHON = "python3"


def _build(name: str, *parts, cwd=ROOT) -> bool:
    command = Command.of(name, *parts).command
    return run(command, f"Building {name}...", cwd=cwd, timeout=None).ok


# ---------- alexb ----------
def _build_alexb() -> bool:
    base = NAMED_SUBPROJECTS / "alexb"
    if os.name == "nt":
        return _build("alexb", "powershell", base / "build.bat")
    return _build("alexb", "bash", base / "build.sh")


def _locate_alexb() -> list[Command]:
    bin_dir = NAMED_SUBPROJECTS / "alexb" / "bin"
    return [
        Command.of(p.name.replace(".exe", "").replace("p15_", "alexb_"), p)
        for p in sorted(bin_dir.iterdir())
        if p.is_file()
    ]


# ---------- juzoou ----------
def _build_juzoou() -> bool:
    base = NAMED_SUBPROJECTS / "juzoou"
    with open(base / "build.sh", encoding="utf-8") as f:
        compile_line = next((line.strip() for line in f if line.startswith("g++ ")), None)
    if compile_line is None:
        print("Could not find compile line in juzoou/build.sh")
        return False
    return run(compile_line, "Building juzoou...", cwd=base, timeout=None).ok


def _locate_juzoou() -> list[Command]:
    base = NAMED_SUBPROJECTS / "juzoou"
    return [Command.of("juzoou_lns", exe(base / "p15_lns"), "--full")]


# ---------- sermer ----------
def _build_sermer() -> bool:
    base = NAMED_SUBPROJECTS / "sermer"
    return _build("sermer", PYTHON, base / "scripts" / "build_cpp.py", cwd=base)


def _locate_sermer() -> list[Command]:
    script = NAMED_SUBPROJECTS / "sermer" / "scripts" / "solve_cpp.py"
    # The script prints its usage, including the list of algorithms, to stderr.
    info = subprocess.run(
        [PYTHON, str(script)], text=True, capture_output=True, cwd=ROOT
    ).stderr
    algorithms = info.split("--algorithm ")[1].split("]")[0].split("|")
    return [
        Command.of(f"sermer_{a}", PYTHON, script, "--algorithm", a) for a in algorithms
    ]


# ---------- tribouchet ----------
_TRIBOUCHET_DEPTHS = (8, 10, 12)
_TRIBOUCHET_TIMES = (30,)
_TRIBOUCHET_BEAMS = (8, 10, 14)
_TRIBOUCHET_PARAMS = [
    (12, 550, 7),
    (11, 550, 14),
    (12, 550, 5),
    (11, 550, 10),
    (11, 550, 11),
    (11, 550, 7),  # Tie-break winner (6.10s vs 9.16s)
    (10, 550, 13),
    (11, 550, 13),
    (11, 550, 9),
]


def _build_tribouchet() -> bool:
    base = NAMED_SUBPROJECTS / "tribouchet"
    return _build("tribouchet", PYTHON, base / "build.py", cwd=base)


def _locate_tribouchet() -> list[Command]:
    solver = exe(NAMED_SUBPROJECTS / "tribouchet" / "solver")
    return [
        Command.of(
            f"tribouchet_d{d}_t{t}_b{b}",
            solver, "--depth", d, "--time", t, "--beam", b,
        )
        # for d in _TRIBOUCHET_DEPTHS
        # for t in _TRIBOUCHET_TIMES
        # for b in _TRIBOUCHET_BEAMS
        for d, t, b in _TRIBOUCHET_PARAMS
    ]


# ---------- booster ----------
def _build_booster() -> bool:
    base = NAMED_SUBPROJECTS / "tribouchet_boost"
    return _build("tboost", PYTHON, base / "build.py", cwd=base)


def _locate_booster() -> list[Command]:
    return [Command.of("tboost", exe(NAMED_SUBPROJECTS / "tribouchet_boost" / "optimize"))]


_AUTHORS = {
    "a": (_build_alexb, _locate_alexb),
    "j": (_build_juzoou, _locate_juzoou),
    "s": (_build_sermer, _locate_sermer),
    "t": (_build_tribouchet, _locate_tribouchet),
    "b": (_build_booster, _locate_booster),
}


def build(authors: str = "ajstb") -> list[str]:
    """Build the subprojects of the given authors, in the given order.

    Returns the letters of the authors whose build failed (empty list = all ok).
    """
    return [letter for letter in authors if letter in _AUTHORS and not _AUTHORS[letter][0]()]


def locate(authors: str = "tjas", ignore: str = "") -> list[Command]:
    """Find the commands of the given authors, in the given order.

    Letters in `ignore` are skipped; unknown letters are ignored. The default
    does not include the booster ("b"): ask for it explicitly, as locate("b").
    """
    commands: list[Command] = []
    for letter in authors:
        if letter in _AUTHORS and letter not in ignore:
            commands += _AUTHORS[letter][1]()
    return commands

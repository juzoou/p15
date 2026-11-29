"""Build all solver subprojects (and the booster), then list the solvers found.

    python quick_start/build_subprojects.py
"""
from lib.solvers import build, locate


def main(authors: str = "ajstb") -> int:
    failed = build(authors)
    if failed:
        print(f"Build failed for: {', '.join(failed)}")
    for solver in locate():
        print(f"{(solver.label + ':').ljust(25)} {solver.command}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

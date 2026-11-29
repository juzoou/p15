"""Reusable building blocks of the benchmarking harness (for developers).

Public functions, one module each (import from the submodule, e.g.
``from lib.solve import solve``):

    solvers.build(authors)             build the subprojects
    solvers.locate(authors)            find solvers ("b" = the booster)
    solve.solve(solver, in, out)       run one solver on one task
    solve.boost(in, out, seconds)      improve an existing solution
    verify.verify(path)                check a solution file
    verify.check_task(path)            check a task file (format + solvability)
    run_process.run(command, ...)      one command with timeout and statistics
    run_parallel.run_parallel(cmds)    resource-aware process pool

Everything else (names starting with "_", ProcessGroup, TrackLogger, report.py,
paths.py) is internal to the harness.
"""

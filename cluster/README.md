# cluster: distributed runner for the harness

A separate subproject next to `quick_start/` and `named_subprojects/`. Nothing in `quick_start/` is changed;
`clusterlib` imports `lib` and `f_bound` from it.

## Run (after `git pull`, nothing else to configure)

    python cluster/run_node.py      # on every worker machine
    python cluster/run_center.py    # on the orchestrator machine

Both files contain their settings as plain code at the top (edit, commit, pull). The node addresses are
written once, in `run_center.py` (`nodes=[...]`): the center connects to the nodes, nodes only listen.
Put the task files in `cluster/tasks/` (`task_dir`). Web monitor: `http://<center>:8080/`.

On start each entry point builds the solver subprojects it needs (`lib.solvers.build`) and records
that in `cluster/.build.lock.json` (per machine, git-ignored). The lock stores a hash of each solver's
tracked files, so a restart never rebuilds, `git pull` rebuilds only the solvers that changed, failed
builds are retried, and an author whose binaries disappeared is rebuilt. Delete the lock to force
a full rebuild. With `CONFIRM_BUILD = True` (default in both entry points) it lists what needs building and asks
`[y/N]` first; declined solvers are simply not offered. Without a terminal it builds without asking. The node offers only what built; the center builds nothing by default (`BUILD_AUTHORS`).

`python cluster/selftest.py [--kill-node]` runs a center and two nodes on loopback with fake 3x3 solvers,
kills the center (or a node) in the middle of the run and checks the result.

## Scoring

A solution file counts only if it is valid **and solved** (every tile on its own place). Its score is the
verified F = 100 * tiles - move cost. Files that leave tiles unplaced get no score; the result is recorded
with the error "not solved: x of N tiles placed". The center verifies the collected files again.

## Pipeline -> code

| Step | Where |
|---|---|
| 1 nodes connected, tasks checked (`check_task`), F bound (`f_bound.upper_bound`), tasks shared | `Center._prepare`, `_wait_for_nodes` |
| 2 queue = (task, solver) commands, solver-major in `solver_priority` order | `order_solvers`, `Center._prepare` |
| 3-5 accept -> stored accept -> solve -> verified score back | `Node._on_command`, `Center._on_message`, `Node._finisher` |
| bound reached -> other commands of that task dropped, task excluded from boost | `Center._close_task` |
| 6 boost plan: remaining time / tasks, per node, with margin | `Center.plan_boosts` |
| 7-9 accept -> stored accept -> boost, one at a time | `Node._boost_worker` (`lib.solve.boost`) |
| 10 request solutions, verify them again | `Center._collect` |

`solver_priority` is a list of glob patterns on solver labels, e.g. `["tribouchet_d12*", "juzoou*"]`: all tasks
get the first pattern's solvers before any task gets the second's.

## Protocol (JSON lines over TCP; the center connects to each node)

center -> node on connect: `welcome` (token, keep-alive period); the node answers `hello` (solvers, slots, tasks, jobs).
node -> center: `keepalive`, `task_ack`, `accept`, `reject`, `result`, `solution`.
center -> node: `pong`, `task`, `command` (solve | boost), `cancel`, `cancel_task`, `get_solution`, `ack_result`.

## Failure behaviour

* Center down: nodes keep working, keep results on disk (`node_work/outbox`) and resend after reconnecting; the
  center replays `state/journal.jsonl` and reconciles in-flight commands with what each node reports.
  A finished journal is not restarted by accident: set `FRESH = True` for a new event.
* Node silent > `node_lost_after_s`: ALERT (repeated every 15 s while missing); > `node_requeue_after_s`: its
  unfinished solves return to the queue and are cancelled on the node if it comes back. Boost commands wait for
  their node (only it has the solution).
* Timeouts / RAM kills / crashes are recorded as results and not retried.

## Decisions you may want to change

* The queue is handed out incrementally (each node holds `slots + prefetch` commands) so priority order holds
  globally, a dead node's work moves, and a closed task wastes nothing.
* A boost runs on the node that holds the best solution (files are only moved in step 10); time is divided per node.
* Tasks that are invalid or unsolvable are not shared (step 1 says share all); the node re-checks what it gets.
* The event clock starts at the first start of the center unless `event_start_epoch` is set.

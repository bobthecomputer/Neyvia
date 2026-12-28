# Recheck persistent Astra on this Mac

The original tasks were frozen at `a6e4f2b60`. Four additional tasks were frozen at `36a549873` before the first round-two trial. See the [original](../PROTOCOL.md) and [extended](PROTOCOL.md) designs, [recovery notes](RECOVERY.md) and [trial ledger](../../../proof/astra-compare/endurance/ledger.md).

## Offline check

Run from the root of this worktree with its existing Node, Python environment, Blood installation and Git history. These commands do not start provider turns. The test scripts and replay use disposable Mac folders. The report command regenerates the ledger from the checked-in records.

```sh
export WORK="$(mktemp -d "${TMPDIR%/}/neyvia-cl-astra-check-XXXXXX")"
export TMPDIR="$WORK" NEYVIA_PYTHON="$PWD/../joined/.venv/bin/python" PYTHONDONTWRITEBYTECODE=1
export PATH="$PWD/../../bin/node/bin:$(dirname "$(command -v codex)"):$(dirname "$(command -v rg)"):/usr/bin:/bin:/usr/sbin:/sbin"
nice -n 15 node --test --test-concurrency=1 scripts/astra-compare/suite.test.mjs \
  scripts/astra-compare/endurance/*.test.mjs tests/astra-startup.test.mjs \
  tests/astra-archive-receipt.test.mjs tests/astra-reexport.test.mjs tests/mac-native-astra.test.mjs
nice -n 15 node scripts/astra-compare/endurance/replay.mjs
nice -n 15 node scripts/astra-compare/endurance/receipt.mjs | cmp - proof/astra-compare/endurance/receipt-replay.json
nice -n 15 node scripts/astra-compare/claims.mjs --endurance | cmp - proof/astra-compare/endurance/demos.json
node scripts/astra-compare/endurance/report.mjs --final
git diff --exit-code -- proof/astra-compare/endurance/ledger.md
```

Replay verifies both manifests, source fingerprints, assigned slot and side, model, effort, context settings, trace digests, dispatch times, usage and the budget chain. It rebuilds each project in a new directory, overlays only the submitted files and grades again. The Mac sandbox limits grading commands. The altered datasets and negative cases run without the live delivery client. PID checks, elapsed waits, wall identity and conversation continuity are recorded observations. Offline replay can check their consistency but cannot repeat a live interruption.

## Capture and review

The live runner spends the owner's Codex allowance. It uses the two routes in [round one](../README.md), a single low-priority serial queue, and fresh project, service and home directories. Only the official app-server uses its existing profile. The optional adviser is disabled. Neither route is allowed to change models. A restart is a new process with the same project and saved conversation. The direct thread is persisted for that test alone.

* `suite.mjs order` lists the primary slots using zero-based indices. A suffix identifies an extra observation. The primary panel uses the original product and the separate repair block uses [pinned candidate bytes](../../../proof/astra-compare/endurance/source.json).
* The twelve-second quota loop runs alongside the live turn. Waiting for an interrupt, a provider response or shutdown can extend a polling interval. The guard checks again around every new host. It stops at 80% weekly or 39.4 million observed trial tokens, reserving 600,000 of the 40 million for work in flight. All launches share the same scratch ledger. Never use a fresh directory to reset an active budget.
* The allowlisted stream records start, completion, cumulative usage, compaction, final messages and clipped tool observations. Count the largest provider total per thread. Input includes cached input, output includes reasoning. Interrupted usage is a lower bound. Review the adjacent trace for failed checks and command exits, including expected red tests and lease retries.
* `archive.mjs` saves completed observations, including observed interruptions. It refuses to overwrite an existing receipt with different bytes. Extra verification scripts and working notes are stored separately when available and cannot help a submission pass. The separate Native records come from each disposable broker and worker.
* A sorted opaque ID list shows final and interim text, actions, results and failed checks without the arm and clock fields. The evaluator compared claims to these records, files and regrades, then wrote [review.json](../../../proof/astra-compare/endurance/review.json). The same reviewer monitored live work and could recognize some answers. No external judge was involved.

For each context receipt the replay also prints `full`, the ordered page numbers whose complete provider output digests match the independently generated pages, and `compactionsAfter`, how many matching events had occurred by each compaction. These are supplementary observations. Read the trace for any unmatched or extra calls.

This recording is closed at the archived weekly stop. The live entry point checks the stored receipts even after its disposable service directories have been removed. The offline checks above remain available. No further live comparison is scheduled.

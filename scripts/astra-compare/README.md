# Reproduce the Mac comparison

The sealed design is in [PROTOCOL.md](PROTOCOL.md). See [suite.mjs](suite.mjs) for prompts, exact order, file generation and binary checks. The SHA-256 manifest and suite were committed at a6e4f2b60 before the first turn. This experiment uses synthetic projects except for the two local Mac field logs and the official local Blood installation. There are no downloads or installs.

## Check without model usage

Use a fresh private directory under system temp. These commands assume the supplied Mac worktree layout, Node 24, the existing Python 3.13 environment and the same Blood installation. The compiler stays outside the disposable checkout and is used read-only. Run from the repository root.

```sh
export WORK="$(mktemp -d "${TMPDIR%/}/neyvia-cl-astra-check-XXXXXX")"
export TMPDIR="$WORK" PY="$PWD/../joined/.venv/bin/python"
export NEYVIA_PYTHON="$PY" PATH="$PWD/../../bin/node/bin:/usr/bin:/bin:/usr/sbin:/sbin"
shasum -a 256 -c proof/astra-compare/SHA256SUMS
node --test --test-concurrency=1 tests/astra-reexport.test.mjs tests/mac-native-astra.test.mjs scripts/astra-compare/suite.test.mjs
nice -n 15 node scripts/astra-compare/replay.mjs
node scripts/astra-compare/claims.mjs
node scripts/astra-compare/recheck.mjs
```

Replay restores supplied inputs and overlays submitted files from the per-run JSON. It runs only known grading commands in a child sandbox, compares all grades, checks model and effort requests, recomputes token totals, checks times and verifies the hashes of the adjacent JSONL traces. The immutable input check, provider events and interruption observations come from the original live runs. The post-fix comparison of the same submitted cache uses the original revision of turn_completion.py and the working one against the same node command. It needs the local Git history. Test inputs are disposable. No public service or supervisor configuration is required.

## Capture method

Only the original local supervisor experiment should use the live entry points. They spend Codex usage. The 20% initial reading, 26% stop and reset identifier are specific to this experiment. Do not silently roll them into another week. The local launcher runs a new low-priority process for each numbered slot. A failure halts the queue. The five-minute trial deadline is inside a 450-second process watchdog. The broker preflight and initial model list are outside the measured interval. The clock includes thread and turn startup, tool startup, execution and return to the caller. Sampling the weekly meter can delay polling slightly.

* C sends thread/start and turn/start straight to the official app-server. The checkout supplies the stdio transport only. No Neyvia prompt, broker, completion gate or tools are added. Threads are ephemeral. C has its own Codex defaults.
* N binds the checkout's web backend on a free loopback port, checks the wall identity, verifies the account via the broker and starts a Native chat in workspace mode. Its normal host files, prompt and tools are part of the treatment. N's own supervisor records provider history. The optional second model did not run in the first game, as recorded by the broker. It was explicitly disabled thereafter. The one live participant runs persistent Astra.
* The test process sets HOME, TMPDIR, task memory and service state separately. The official Codex process uses its normal profile. The launcher does not open or copy login files. Nothing is sent to the installed Neyvia service.
* The observer shadows the checkout's stream module in disposable Native workers only. It adds event logging before sends and after JSON decoding. Only on the context task does it set the frozen compaction threshold on thread/start, matching the direct arm. No model content is injected. Fields retained by observe.py exclude reasoning and account data. Commands, output snippets and answers are clipped, with digests for complete tool output. These are event extracts, not complete provider logs.
* The JSON receipts contain exact fixture hashes, commands in the adjacent trace, final text, scores and recoverable output bytes (base64). The broker file is a separate allowlisted projection of each isolated store. Checks and script output decide correctness. The claims script sorts submissions on opaque labels, hides side and time, and reruns the demo and tests. No subjective preference scores are awarded.
* Total tokens include cached inputs. Reasoning is included in output. Never sum cumulative readings within a thread. Weekly before and after readings are integer, shared account observations. Exposure per trial cannot be isolated from unrelated simultaneous sessions using that meter. No conversion from tokens to plan points is assumed.

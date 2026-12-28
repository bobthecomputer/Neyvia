# Output comparison

## Host verification

Run from the root with a Python interpreter that can import the project packages, the exact o200k
tokenizer and Node 22 or later. The assertions run in Node against the modules through local command
adapters. The checks use synthetic data, new SQLite scopes and disposable files. No live chat or model
provider is needed for these checks. Use an unused file for `MEASURE`, or omit that variable to skip
the longer growing-store trial.

```sh
PYTHON=/path/to/project/python MEASURE="$D/metrics.json" node scripts/harness-evolution/verify.mjs --base
node --test --test-timeout=70000 tests/release_memory_drafts.test.mjs tests/nx-turn-control.mjs
```

The stop-confirmation test uses a real 45 second deadline. A 20 second runner cutoff
cancelled it. The connected comparison subtracts the original request's token count from
the whole sent message. The other host comparison measures the standalone turn note.
In connected chat, a reading rendered by the host replaces a presentation instruction.

The base arm reads the changed modules from Git object `8aab4bb89` into a temporary import directory.
The installed app and other checkouts stay untouched. Run from this branch to compare with the same dependencies.
Record sizes use actual request and result JSON. For optional tools `core` omits the native visibility and
timestamp fields, `tokens` includes them and `envelope` includes the entire local registry receipt.
Do not add those nested counts together. Which layers are sent depends on the client.
Timing starts immediately before dispatch to the native registry and ends at return. It includes local receipt
handling and excludes model generation, network delays and the agent's work to prepare alternatives.
An unresolved attempt costs time. A measured bound or counterexample answers the question. A refusal or
request for missing evidence does no trial. The trial count and time by type remain available in the JSON.

## Blind outputs

Frozen before generation. Nine realistic short requests per domain. For each, the same source, output constraints, fresh Apple on-device Foundation Models session, greedy generation and output limit. The only intervention is the specialist line returned by the host. This isolates the rewrite, excluding presentation instructions, memory, tools and optional review. No provider change in Neyvia.

Before reading the key, judge the actual A and B deliverables against the plain request and identical material. First prefer a correct, usable result respecting explicit constraints. Then prefer concrete improvements in the requested dimension. For games consider playability or physical consistency, for interface copy recovery and state clarity, for writing fidelity and voice, for code behavior and cost, for study correct reasoning and transfer. More jargon or length earns nothing. Tie equally useful or equally failed pairs. Missing generation stays missing. No selective retries. The evaluator is the implementing agent, blind to assignment, not an independent panel. Text specs are judged as specs, not as rendered games.

Use a new empty directory D and PYTHON pointing to the project interpreter. From the repository root run these commands on a Mac with the available system model.

```sh
p=scripts/harness-evolution
node "$p/compare.mjs" prepare "$D"
swiftc "$p/generate.swift" -o "$D/generate"
nice -n 15 "$D/generate" < "$D/jobs.ndjson" > "$D/results.ndjson"
node "$p/compare.mjs" blind "$D"
# Inspect only blind.json. Save grades.json as [[winner, reason, ready], ...] in index order.
# Winner is A, B, = (tie), or ? (missing). Freeze before opening key.json.
# Ready is A, B, both, neither or ? (incomplete pair).
node "$p/compare.mjs" score "$D"
```

The first score verifies the two jobs against the original inputs and saves the differing lines
in `readings.json`. This file plus `blind.json`, `grades.json` and `key.json` are enough to recount an archived run.
The key is only a random list of A/B positions. Where both prompts are identical the second table
excludes that pair, regardless of which output won.

Separate absolute check added during initial grading, before opening any assignment key. A relative
winner can still be broken. Count a result as ready only when it delivers the requested artifact,
meets the explicit constraints and makes the requested change without a substantive edit.
Formatting polish is allowed. Wrong logic, invented facts, material omissions, contradictory steps,
fabricated test claims and length violations fail. Do not silently drop non-runnable results.
On the material study, readiness requires a valid control array, correct metal behavior, all given
swatches within five percentage points, and a visible change addressing the request.

Use the first 45 to diagnose mistakes. Prefer more usable outputs first and use pairwise wins
as a tie-breaker. Remove or replace unsuccessful directions before the 50-case comparison.
Treat small subgroups as diagnostic. Keep the two runs separate and state any later pruning.

The initial version appended its aid after the source, like the connected host. It lost on
readiness. The development run tests the same shorter direction in two positions, without a
plain arm. Pass `cases order` after the directory at preparation. The assignment key marks
the cue-first side, with the cue-last side as control. Both use fresh generation. The original
plain scores are historical reference only. The evaluator has seen the tasks, so only the
separately frozen confirmation set can check transfer. For a cue-first comparison with no aid
on the control side, use `before` in place of `order`. The default is `after`. Keep `layout.json`
beside the other archived files for each new run.

### Visible reading

The blind test isolates the effect on the work. Test presentation separately with
`SHOWN_DIR="$S" node "$p/verify.mjs" --base` and the same Swift runner. Ten fixed
requests, two per domain, send the entire connected-turn message. Same project context
in both arms. Grade the visible result for a short separate opening line naming the
part, intended change and a way to tell whether it worked, followed by the requested
work. Copying instructions, a plan without work or an introduction without an observable
check does not count. This is a compliance check and does not add wins to the blind score.

### Supplemental code checks

After freezing the pilot grades, the code snippets were read individually before authorizing
their exact content for the separate behavior check. Only run it on those reviewed bytes.
Do not add hashes for arbitrary output. The VM isolates test state and is not a security boundary.
Use Node 24 with an empty environment and read permission restricted to the check and its input.
Before looking at either new set of code answers, freeze checks for the 10 `confirm`
and 8 `connected` tasks. Use `controls` to test 27 working implementations and three
negative examples without reading any model output. Use the same command with the
suite name after inspection. Include missing outputs and syntax errors in the report.
Review bindings, function names and asymptotic costs manually. For generated test
cases check that the assertions detect deliberately broken implementations.

For `confirm`, `extra` holds two follow-ups after reading the blinded answers.
A fulfilled object can legitimately have a field named rejection. A sorted input
should be usable without copying the entire array. A proxy counts element reads
for a lookup past the end at lengths 128 and 4,096. The regular checks were
committed at `f8a3cbbed`. The two extra checks are diagnostic. Syntax errors in
the single-expression wrapper can mean the answer also included top-level code.
Use a separate syntax check to distinguish those cases.

```sh
suite=initial
env -i "$(command -v node)" --no-warnings --permission \
  --allow-fs-read="$PWD/scripts/harness-evolution" \
  --allow-fs-read="$PWD/docs/research/harness-evolution/$suite/blind.json" \
  scripts/harness-evolution/behavior.mjs "$suite"
```

The runner verifies one working control per task, then tests the returned functions
in fresh contexts and the SQL in memory. It checks ties with and without the index,
records requested delays using a test clock, checks lookup probes on a virtual sorted array
and looks for weak storage in the source. It does not measure real wait times or garbage
collection. These observations supplement the original grades. They never replace them.

## Corrections

The six synthetic corrections in `lessons.json` each supply an extractor record and two different later requests. Test capture, the SQLite store and the generated memory packet with the actual application modules. These records isolate admission and recall from model extraction. They do not measure a live provider's ability to recognize corrections.

Generate three outputs on each later request with the same runner. The arms are the request alone, the full packet from the base revision, and the full candidate packet. The registered checks in `compare.mjs score-lessons` count one specific repeated error per output. Inspect the results for false matches and report disagreements. Missing answers stay missing. A passing format does not establish that the rest of the answer was good. The generated examples are never executed.

Try a shorter policy when the only memories are automatically captured corrections. Replay the
same twelve later tasks. Keep the change only if full packet cost falls and the number of repeated
errors does not increase. Check both seeded and extracted lessons. Reuse unchanged plain and base
outputs. Memory IDs are allocated by the store and may differ between runs.
For policy-only trials, use the same synthetic IDs in both arms and check that
the packet from the first record onward is byte-identical.

The `--base` option overlays the measured modules from `8aab4bb89` in a temporary directory. It only reads Git objects. Run from the repository root with PYTHON set as above and a fresh directory L. Random memory IDs and timestamps cause small differences in token counts on each run.

```sh
LESSON_JOBS="$L/jobs.ndjson" node "$p/verify.mjs" --base
nice -n 15 "$D/generate" < "$L/jobs.ndjson" > "$L/results.ndjson"
node "$p/compare.mjs" score-lessons "$L"
```

## Independent extraction check

For this separate test, the runner receives the actual extraction prompt through the existing adapter seam, one synthetic message per empty project. Use a fresh directory X. The on-device model returns structured items under the same field names and allowed kinds as the production schema. Replay feeds the exact local answer back into the real checks and refuses to score a changed prompt. This does not select or modify a provider in Neyvia.

```sh
EXTRACT_DIR="$X" node "$p/verify.mjs"
nice -n 15 "$D/generate" < "$X/jobs.ndjson" > "$X/results.ndjson"
EXTRACT_DIR="$X" node "$p/verify.mjs" --replay
```

Count accepted pitfalls preserving the prevention step for the six corrections. Check recall on both later requests per correction. The three negative controls are a question, a one-time request and an ordinary task. Any lasting memory from them is a false positive. Missing generations and summaries that alter intent are failures here. Keep this score separate from the controlled recall experiment.

The original schema uses an items array. To measure that version, add `--base` on both Node calls and use the generation source from commit `d42b02d1e` with that schema. For the candidate, the same request contains two arrays, one with named lesson fields. No second inference call. Setting `LESSON_JOBS` to an unused file during replay saves tasks for the actual extracted memories. Concatenate both sets of jobs to compare later error rates. The `plain` jobs remain the same.

In a new directory add `--extra` on both Node calls to use the 14 independent cases in `corrections.json`. Count a usable lesson only if the action preserves the requirement, the description has the right polarity, the cause is supported or unknown and the held-out request retrieves it. Count the four negative controls and two ordinary preferences separately.

After inspecting the extra cases, freeze a new set before changing admission. Use `--crosscheck`
on both calls for twelve new corrections, three controls and two preferences. Same rubric.

For the repeat study, use `--repeat` on both calls. The store starts with one controlled correction from
`lessons.json` in each project. At `cc79a3315` the on-device model also read the earlier summary.
The next version omits the prior lesson from extraction and keeps it available for local merging.
Grade the stored results against `repeated.json`. For four paraphrases, require one correct reminder.
For two changes of mind, require the new instruction and no superseded instruction.
For four unrelated corrections about the same subject require both actions to survive and be returned.
Record a genuinely revised record separately from an extraction that simply left the first record alone.
For another eight cases, frozen before the second merging rule, use `--repeat-check` on both calls.

The worked example was copied into two unrelated outputs on the twelve-case check. Test a shorter
instruction without a chart example on the first six corrections and those twelve, using fresh
generation. Keep it only if it preserves at least five of the six corrections and nine of the twelve
later actions, does not increase false saves, and improves the total of fully correct records. If
so, also check all eight other corrections, both repeat sets and the ordinary preferences. Check
the behavior with the same host rules on both variants. These are development comparisons.

### New tasks after extraction

The original twelve corrections from `crosscheck.json` have a second set of downstream
tasks in `later.json`. Freeze this file before collecting outputs. Only the new task
and the packet reach the model. The correction-specific criterion in the final column
goes to the evaluator. Neither arm has any previous chat history.

Use the base and candidate extraction procedure with `--crosscheck` and add `--later`
on replay. The candidate reuses the saved extraction outputs, as the extraction
messages must be identical. Direct `LESSON_JOBS` to `baseline.ndjson` and `recall.ndjson`
in a fresh results directory, respectively. Use the paired prepare, blind and score
commands with suite `later`. The two sides are base and candidate memory. In this
comparison only, grade whether the documented correction was followed. Tie if both
pass or both fail. Mark incomplete pairs missing. Record other substantive issues in
the reason. Freeze all grades before reading the key. Retain the full inputs for audit.

## Confirmation

A second set of 50 cases was frozen before the first assignment key was opened. These are different tasks, ten per domain. Add `confirm` as the last argument to the prepare, blind and score commands in a new directory. Use the same grading rules. Freeze complete grades before opening this second key. Do not select only matching subjects or retry missing generations. Report both the full outcomes and the results among interventions. Where the final candidate does not add a reading, generation noise cannot earn an improvement.

### Whole connected messages

The other comparisons isolate the specialist instruction. In `connected.json`,
use 40 new tasks (eight in each field), with the original user request alone in one
arm and the actual `with_turn_brief` output for the connected host in the other.
There is no earlier project memory. Group-specific instructions, if present,
travel exactly as the host supplies them. In both arms the project context is the
same separate input to the Swift worker. Run prepare, blind and score with suite
`connected`. Use the current Swift runner, including its project context branch,
and archive `notes.json` after grading. Score the final output under the same rules,
including ties, missing generations and readiness. Exclude unchanged prompts in the
intervention table. Score using the current host version after any pruning from
the 50-case comparison. No changes to the task set after looking at those results.

## Handover

The verifier first exercises deliberately incorrect files, matched clean controls and a persistent defect. For a separate trial, generate 12 real first drafts from `handover.json`. Give the same files to the base and candidate completion loops. Run the existing model checker in neither arm. Ask for a second draft only when the loop requests it, including its exact repair note. Stop there. Check counts, literal strings, JSON shape and whether the content still fulfills the request. Report unchecked or missing cases separately. No commands or generated scripts run from either draft.

```sh
export HANDOVER_DIR="$H"
mkdir -p "$H/draft" "$H/repair"
node "$p/verify.mjs"
nice -n 15 "$D/generate" < "$H/draft/jobs.ndjson" > "$H/draft/results.ndjson"
node "$p/verify.mjs" --base --replay
nice -n 15 "$D/generate" < "$H/repair/jobs.ndjson" > "$H/repair/results.ndjson"
node "$p/verify.mjs" --base --replay --final
unset HANDOVER_DIR
```

In the first three trials the runner included a saved draft, then the host note,
in a single message. Two of seven last repairs contained text from the host.
To distinguish a model issue from a message-boundary issue, use the same draft
results in a new directory. Add `--separate` on both replay commands. This creates
the original user and assistant messages in a fresh on-device transcript and
sends the exact host note and file-only request as the next message.
Do not count different trials on the same initial draft as independent tasks.

To check the shorter note on fresh tasks, add `--followup` on all three commands
and use `--separate` for both replays. Use a fresh directory. Score all sixteen
in `handover-check.json` against their explicit constraints, including skipped
requests. Inspect the final text or parsed data for substantive errors separately.
Retain failures and do not silently retry or count an unchecked file as a verified one.

## Visible material check

The three separate tasks in `materials.json` use the same paired protocol with the final argument `materials`.
Inputs are a vague request plus fixed shader controls, measured swatches and a starting surface.
The renderer accepts only eight integers in range. It never interprets code, prose or missing fields as settings.
After the blind step run `node "$p/surfaces.mjs" "$D"`. Inspect the resulting sheet of three materials.
Within each comparison, keep geometry, light, palette, noise and camera fixed. Compare each side against
the current texture and against its peer. First prefer a usable array with correct metal behavior and
the closest match to the supplied reference readings. Within five percentage points on all readings,
prefer the more legible wear, grain at close range and less distracting repetition at play distance.
Tie equal results. An absent generation is missing. Freeze grades before reading the key.
This tests control of an existing shader, not texture authoring from scratch or a shipping game.

The initial three failed. For the next material reading run the same three for development,
and six additional tasks frozen separately in `surfaces.json` for transfer. Use `surfaces`
as the suite name in both scripts for the six new pairs. Use the same abstentions, readiness
rule and image settings. Keep the original three scores separate. In particular, changing
albedo alone does not satisfy a request to break up visible repetitions.

After the metal wording trials, test whether explicitly increasing weak variation helps.
Both sets are now development cases. Require at least two of nine usable aided outputs,
more ready than plain and more wins than losses before considering it for the default.

The extra emphasis on variation failed. Check whether a shorter instruction focused
on the stated defect helps for repeats or a plastic finish. Use the same thresholds
and compare the existing instruction on all nine. Reuse unchanged plain outputs from
`material4` and `surfaces3` by exact prompt match. The assignment remains hidden
during review, but repeated outputs can be recognizable. These are development results.

The broad overhaul instruction passed the development threshold. The separate repeat
and plastic wording did not improve readiness. Keep the original sampling instruction
for repeats and focused edits. Use the reference and bare-metal checks for broad
overhauls. Test this exact selection on six new materials in `transfer.json` with
suite name `transfer`, layout `before`, identical lighting and the same grading rules.
Report all six and readiness separately from the nine development tasks. Do not select
another variant on these six. The independent 50-task run still includes four game
textures with different output formats.

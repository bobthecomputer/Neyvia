# Native chat context policy

Neyvia SDK chats read `config/neyvia_context_policy.json` when a run starts. CLI
harnesses own their context management. Existing runs are not interrupted.

## Fading history and shorter tool output

The default is `history: "fading"`, `recentSteps: 24`, `recentTokens: 48000`,
`wakeLines: 96`. The verbatim window is also capped at 40% of the route trigger
(with an 8,000-token floor). When either limit is exceeded it jumps towards half
both limits, then stays put until it fills again. This preserves a stable prompt
prefix between jumps. Older completed steps become notes of at most 280 UTF-8
bytes, arranged in an age-faded wake packet of at most 96 lines. The latest authored
request is restored exactly when it is outside the window. Full saved steps remain
under `.agent_control/fading_history/<session>/steps`; `history.recall` finds them
and `history.zoom` pages their complete original output by step and offset.

Within that window, tool calls and result envelopes remain intact. The newest
three tool results, results referenced by the latest user or assistant message,
failed outputs and non-text outputs stay in full. Reference protection recognizes
call ids, step numbers, named tool results, quoted text and file paths; it is conservative,
not a semantic reference resolver. Older completed text outputs over approximately
1,500 estimated tokens may become a short head/tail excerpt with a `history.zoom`
step reference. New masks are committed only in batches saving at least 8,000
estimated tokens. Selected masks survive restarts; a newly referenced result is
restored. The durable SDK messages and full step files are never shortened.

`NEYVIA_MASK_TOOL_OUTPUTS=0` disables output masking. `NEYVIA_FADING_HISTORY=0`
or `history: "full"` disables fading. In full mode semantic compaction retains a
small verbatim tail, plus user anchors and verified continuity evidence; it does
not retain 65% of the trigger as verbatim tool output. A character safety bound
still applies to model input. System instructions are never summarized.

## Semantic folds and Compact now

A semantic fold covers only records already outside the fading window. Changing
per-call memory/feed packets stay outside the checkpoint hash chain. A saved fold
is reused until enough additional faded history accumulates: `foldEveryTokens`
is 40% of the trigger, bounded to 24,000-160,000 estimated tokens. Long records
are clipped for the summarizer, and legal tool-pair boundaries determine checkpoint
positions. The checkpoint is saved between chunks. Unreadable replies get one
format retry; an automatic failed fold preserves the last valid checkpoint and
continues with fading, with a retry floor to avoid repeating the failed fold each
call. Full-history mode can use mechanical notes when the model fold fails.

The connected-chat **Compact now** action uses the native adapter's compact hook.
It follows the existing native launch/profile path and handles `/compact` as an
operator command before the ordinary agent loop. It forces a semantic fold of the
faded portion immediately, bypassing the accumulation threshold. It never runs
ordinary tools. An already folded or short chat reports that there is nothing new
to fold. A failed fold reports failure and preserves the previous checkpoint.
Because fading has already replaced older output with short notes, adding a semantic
fold can increase the prompt; no savings are promised for this action.

The existing `context.compaction.started`, `.progress`, `.completed`, `.failed`
and `.measured` events continue to carry fold status. A manual action reports its
before/after full-prompt estimates explicitly; provider measurements remain unknown
until real provider usage is reported. `NEYVIA_NATIVE_COMPACT_NOW=0` disables the
manual native action. Codex app routes keep their own internal history and must
compact in Codex; the native SDK action is unavailable for those routes.

## Oversized requests

When the provider rejects a request as too long, Neyvia retries only that model
request with tighter history targets at 85%, 70%, 50%, then 35% of the original
rejected prompt estimate. There are at most four retries. Completed tools never
run again; tool pairs, system instructions, the latest request and the newest
response/tool group survive. A stream which has already emitted data is not retried.
If protected content alone cannot fit, recovery ends early with a plain-language
error and the full saved chat is preserved. Other provider failures are not size
retries. `NEYVIA_CONTEXT_OVERFLOW_RECOVERY=0` disables this recovery.

## Route budget

`mode: "capacity"` is the default. Capacity triggers at the minimum of 85% of the
context, the advertised input limit, context minus the actual output reservation,
and the 400,000-token `compactAtTokens` ceiling. Set that ceiling to `null` to remove
it. `avoid-price-increase` also triggers at 90% of the first explicitly documented
higher context-price tier. Flat rates and time-of-day rates do not trigger that mode.
An unspecified output maximum reserves and sends 10% of context, bounded to
4,096-64,000 tokens and the route's advertised output maximum (16,000 if absent).

The provider/model match is exact in the Models.dev cache. Local route overrides
may supply `contextTokens` and `inputLimitTokens`. A known DeepSeek bootstrap is
labeled as documented; other unknown routes use a labeled 32,768-token assumption.
Only catalog or explicit override sizes are shown as known windows. Token estimates
include instructions and tool schemas; actual usage replaces estimates for an
identical prefix. Estimates are not provider billing or tokenizer measurements.

## Replay and measurement interfaces

`grant_agent.fading_history.replay_model_input(messages, policy, *, at=None,
session_id="", recent_steps=24, recent_budget=48000, wake_lines=96, sections=(),
fold=None, measure=None, character_budget=240000)` is a pure replay of saved SDK messages. Policies are
`full`, `fading`, `fading+mask`; `at` is an exclusive record offset. It uses the
runtime renderer and reconstructs window/masking jumps at preceding response
starts, then normalizes records, applies the safety bound and places supplied
packets. Supply the runtime session id, limits, fold and dynamic section strings
for the same input; use `character_budget=max(240000, 3 * route_trigger)` for the
runtime fading safety bound. Instructions/tools remain separate SDK arguments. For token
comparisons pass the same measure callable to every arm. No history files are read
or written. Custom previously authored ledger summaries require the runtime ledger;
the pure replay reproduces the automatic deterministic ledger.

`await grant_agent.session_compaction.run_native_fold(items, boundary, summarizer,
path=caller_owned_checkpoint, policy=None, meter=None, force=False, emit=None)`
runs the real fold with a supplied async `summarizer(previous, projected_records)`
returning JSON text. It returns the note and stats. Scratch measurement must use
a scratch checkpoint path. Mock summarizers measure scheduling and token sizes,
not continuity quality or provider cost. See the NATIVE lane receipts for the
five-chat masking replay and the long-chat fold scheduling measurement.

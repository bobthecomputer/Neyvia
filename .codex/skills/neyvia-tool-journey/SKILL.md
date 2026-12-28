---
name: neyvia-tool-journey
description: Run Neyvia's reusable manual discovery, real Ask card, saved answer and Preview capture journey with the currently selected model, including smaller models such as DeepSeek.
---

Keep the selected provider, model and effort. Never launch a replacement model.
Use the existing authenticated chat and a currently served Preview URL.

1. Discover `neyvia.program.journey` and `neyvia.program.journey.status` with the
   running harness's tool search and description. Load the `program-calling`
   manual. Use returned schemas and native names; transport spellings can differ.
2. Start `neyvia.program.journey({"url":"<current Preview URL>"})`. Do not pass a
   runId from an earlier execution. An optional `waitFor` CSS selector requests
   that visible element before capture; it cannot certify complete hydration.
3. Retain the returned runId, questionId and receiptPath. `waiting_input` means
   the real Ask card was saved and requires the person. End this turn. Do not
   answer the question yourself, call an answer endpoint, invent a clicked
   answer, or poll with repeated tool calls. Never use an earlier question.
4. After the person answers the card, resume the same tool with only its runId.
   It reads that exact saved answer, uses Desktop or Phone to choose capture
   width, inspects the URL, captures a fresh PNG, and verifies the PNG hash.
   A typed/non-option answer or expired card fails visibly: start a fresh journey
   if the person still wants to run it. No answer is accepted as a tool argument.
5. Read `neyvia.program.journey.status({"runId":"<returned runId>"})` and report
   the actual status, manual hash, question identity, stored answer/timestamp,
   capture path/hash/engine, and all blocked or failed stages. If image viewing
   is available, view the returned PNG separately and say whether you did so.

A new invocation starts with a new run and question. A resume never reuses an
old journey's answer. A completed run is read without replaying capture. Missing
or changed PNG bytes make the status stale. Failure retains the successful
steps; do not report completion because only a card or screenshot exists.

The tool does not launch or independently attest a model. Identify DeepSeek only
from the actual selected chat/provider or provider run receipt. The question
store attests a saved owner answer, not whether it was clicked or typed; an
observer must verify the click in the live UI. Static HTTP text, a captured PNG,
model image inspection and complete page hydration are separate observations.
This bounded journey grants no approvals and proves no universal provider parity,
semantic search, design quality or whole-product acceptance.

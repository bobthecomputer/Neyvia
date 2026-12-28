# The labelled cases LAYA's memory rules are tested with

`python tools/laya/bench/memory_replay.py` asks every case and teaches it afterwards, from an empty memory. Nothing
here is shipped knowledge: LAYA starts empty on a new computer.

One JSON object per line. `state` is exactly what the question sees, `label` the correct answer, `split` is `train` or
`test`.

| File | Cases | Always giving the same answer is right in |
| --- | --- | --- |
| `cl_route.jsonl` | 473: does this request belong to the proposed manual? | 354 (yes) |
| `page_done.jsonl` | 160: has the goal on this page been completed? | 144 (no) |
| `taste_triage.jsonl` | 108: repair the page first, or ask the critique? | 74 (ask) |

**Where they come from**

- `cl_route`: procedure goals of the shipped manuals and the requests of `config/cl_benchmark_1.1_tasks.json`. Each one
  was proposed a manual by a vocabulary that had not read it; requests without a proposal are left out. `serve` lists
  the manuals that serve the request. `tools/laya/build_route_vocab.py` writes this file.
- `page_done`: the text of 12 web pages written by language models and of 28 Neyvia manual pages, cut at 3,000
  characters. The goal names a phrase that is on the page or on another one, with or without a receipt.
- `taste_triage`: the automatic checks of 108 pages written by language models. `criticPassed` is what a model's
  critique said about the page. It is not the label: it often rejected a page in which the checks had found nothing.

**What they can show.** That a rule contradicts itself or answers without enough evidence. In `page_done` and
`taste_triage` the label follows from the state (`page_done`: the phrase is in the text and a receipt says the action
happened; `taste_triage`: a check failed), and the requests were written by the people who wrote the manuals. So no
accuracy measured here says how often LAYA is right for real users. Quote a result only together with the number of
cases asked, answered and right, and the last column of the table.

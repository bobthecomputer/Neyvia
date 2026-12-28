# LAYA

LAYA is a small layer in front of Neyvia's main model. It repeats answers that were verified on your computer, and gives
the main model a quick hint on small typed questions. Setup is in [docs/LAYA_SETUP.md](../../docs/LAYA_SETUP.md).

| Folder or file | What it is |
|---|---|
| `laya_system1/` | The service: small model, memory, question sets. Runs with Neyvia's own Python |
| `question_sets/` | The questions Neyvia asks, with what may be remembered for each |
| `bench/` | The measurements below, to repeat |
| `capabilities/` | Lists and trained numbers for LAYA's tools; each names its source |
| `model_pack.py`, `models.json`, `pack/` | Build and check the model pack; the checksums of the released model |
| `build_route_vocab.py`, `route_vocab.json` | The words by which a manual is proposed for a request |
| `laya/` | Convai Innovations' Laya 0.3.4, unmodified. See [NOTICE.md](NOTICE.md) |

## What was measured

Released small model `g3-c2`, December 2026, on one busy Apple-silicon Mac. Nothing was measured on Windows or Linux.

| | Questions | Right | 95% interval | Blind guessing |
|---|---:|---:|---:|---:|
| Kinds of work it was trained on (typed-decisions, test split) | 2,000 | 53.3% | 51.1 to 55.5% | 31.8% |
| JevBench, public questions; the model was picked there as the best of 432, so this is too high | 231 | 49.4% | 43.0 to 55.8% | 31.8% |
| Kinds of work it was **not** trained on: a model trained the same way without one of four kinds, asked about that kind | 6,000 | 37.2% | | 31.8% |

Always giving the most frequent answer to each repeated question of the first row is right 52.2% of the time, and only
counting the words that an option shares with the situation reaches the same 37% as the third row. So the model is a weak
hint, and **it never decides alone**: none of its answers passes the 95% gate, and the service marks them
as uncalibrated.

What may pass is an answer from LAYA's memory:

- the same question about the same whole page or request was verified before, and no lesson disagrees; or
- for the question "repair the page first, or ask the critique?", at least 59 different verified cases with the same check results agree and none disagrees. 59 of
  59 means at least 95% right with 95% certainty. The rule before asked for two, which means 22%.

Lessons that only look alike never answer. A picture named under `image`, `screenshotPath` or `screenshotPaths` anywhere in
a lesson counts by its content, so a new screenshot under the old name is a new case. For lessons taught inside the app LAYA names the most similar ones as advice, without a
confidence. `bench/instant_replay.py` measures it on made-up cases:

| | Result |
|---|---:|
| New cases answered alone | 0 of 2,700 |
| Exact repeats that get the taught answer | 2,700 of 2,700 |
| Corrected answers, taught under the same source, that replace the old one | 1,080 of 1,080 |
| Advice right when a single "not", number, date or word order turns the answer round | 46 to 57% |

Replaying 738 labelled cases in 40 random orders, each asked first and taught afterwards:

| Question | Before: answered alone, wrong among them | Now: answered alone, wrong among them |
|---|---:|---:|
| Does this request belong to this manual? | 3.3%, **16.3% wrong** | none |
| Is the goal on this page completed? | 91%, none wrong | none |
| Repair the page first, or ask the critique? | 87%, none wrong | 6.2%, none wrong |

The old rule also said "done" with full confidence for seven of seven pages whose goal was not reached; now for none. Those
cases were written for the test, so the table shows that a rule is careful, not how often LAYA is right for you.

## Repeat it

```bash
python tools/laya/bench/floor.py ~/.neyvia/laya/laya-small-g3-c2
```

```bash
python tools/laya/bench/model_bench.py ~/.neyvia/laya/laya-small-g3-c2 --typed test-00000-of-00001.parquet --jevbench path/to/jevbench
```

```bash
python tools/laya/bench/memory_replay.py
```

All three need `numpy` and `tiktoken`. The first checks 200 frozen answers and needs no other data. The second needs `pyarrow`, the test split of
`LocalLLaMA/typed-decisions` and a JevBench checkout. The third needs `corpora/`, which is in Neyvia's repository but not in
the installed app.

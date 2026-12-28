# LAYA: Neyvia's small local model

LAYA answers small, typed questions on your own computer: is this page finished, does this request belong to this
manual, which of these options fits. It answers alone only when it has seen enough verified examples of the same thing.
In every other case Neyvia asks your main model, exactly as it does without LAYA. Neyvia works fully without it.

## Install

Download `laya-small-g3-c2.zip` (13 MB, 17 MB unpacked) from
[Neyvia's releases](https://github.com/bobthecomputer/Neyvia/releases). It holds data only, no program.

On a Mac or Linux:

```bash
mkdir -p ~/.neyvia/laya && unzip ~/Downloads/laya-small-g3-c2.zip -d ~/.neyvia/laya
```

On Windows, in PowerShell:

```powershell
Expand-Archive "$HOME\Downloads\laya-small-g3-c2.zip" "$HOME\.neyvia\laya"
```

If your browser already unpacked it, move the folder `laya-small-g3-c2` into `.neyvia/laya` in your home folder.

Neyvia notices the model within half a minute, checks that it is complete and unchanged, and starts LAYA; no restart is
needed. Nothing else is needed either: no graphics card, no extra Python packages, no internet, no account.

To check the download first, its SHA-256 must be `f9b75d6f14c05d16f90c826405ae8541d4134c3364bd97af91aac44458417fbd`.
On a Mac:

```bash
shasum -a 256 ~/Downloads/laya-small-g3-c2.zip
```

On Windows, in PowerShell:

```powershell
Get-FileHash "$HOME\Downloads\laya-small-g3-c2.zip"
```

With a copy of Neyvia's source and any Python 3 (`py` instead of `python3` on Windows), this compares every file inside:

```bash
python3 tools/laya/model_pack.py check ~/Downloads/laya-small-g3-c2.zip
```

## When something is wrong

Neyvia's LAYA page says what LAYA is doing and why it is not. The full log is `.neyvia/laya/service.log` in the workspace.

| Message | What to do |
|---|---|
| LAYA's small model is not installed | Follow the steps above |
| The small model is incomplete, or its checksums do not match | Close Neyvia, delete the model's folder in `~/.neyvia/laya` and unpack the pack again |
| LAYA is loading | Wait a few seconds; up to a minute on a very busy computer |
| The LAYA service did not become ready in time, or stopped | Neyvia tries again by itself. After five failed starts it stops and says so. The reason is in the log |

## Settings

Optional: `.neyvia/laya/config.json` in Neyvia's own data folder. The same file inside a project can only switch LAYA off or change
numbers; it cannot name a program, a model or an address, because you may have downloaded that project. Write only the values you change; an unknown name or a wrong value
is ignored and named in LAYA's status.

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `true` | `false` switches LAYA off |
| `port` | `48841` | First address to try on this computer; a taken one moves LAYA to the next |
| `project` | empty | Another folder with the small model |
| `memoryCapacity` | `4096` | How many verified answers LAYA keeps |
| `cpuThreads` | `4` | Processor threads for the larger model |
| `startTimeoutSeconds` | `150` | How long a start may take |

`NEYVIA_LAYA_URL=http://127.0.0.1:<port>` points Neyvia at a LAYA service you run yourself. It must be on this computer.

## What LAYA keeps, and how to delete it

Everything stays on your computer, in `.neyvia/laya/` of the workspace:

- `system2.sqlite`: LAYA's memory. Whole pages and requests are kept only as fingerprints. Readable are the few features a
  rule needs, such as one word of a request, the names of the options and the answers. `system1.sqlite`, if you have it, is the
  memory of an older LAYA: it was copied once and is left alone, so that you can go back to that version.
- `outcomes/`, `route-outcomes/` and `instant.sqlite`: verified results and the lessons taken from them. These hold the short
  facts a lesson is about, such as a goal, a page address or a request. LAYA repeats a taught answer only when exactly the same
  is asked again. A picture named under `image`, `screenshotPath` or `screenshotPaths`, at any depth of the input, counts by what
  it shows, not by its file name; a file named anywhere else is only its name. Lessons that only look alike are shown as advice.
  If you forget a lesson while LAYA's service is stopped, a note without its text stays in `outcomes/forgotten/` until the
  service runs again and has dropped the lesson too.
- `glance-images/`: pictures you asked LAYA to look at, and the picture features beside `instant.sqlite`.
- `decisions.jsonl`: which decisions LAYA took or handed on, with the beginning of the request.
- `cpu-weights/`, if you have it: a copy of the larger model that an older LAYA made, about 1.6 GB. Nothing uses it any more; you can delete it.
- `service.log`: the log. How Neyvia reaches its own service is in `~/.neyvia/laya/services/`, one small file for each workspace.

A lesson you undo is deleted after 14 days; until then you can bring it back. Decisions nobody confirmed also go then.

Close Neyvia and delete `.neyvia/laya/` to forget all of this. Neyvia's own record of results,
`.neyvia/learning/results.sqlite3`, is separate and also holds what LAYA was told; delete it too if that should go. The model itself never changes.

LAYA listens only on this computer. It refuses web pages, and only the Neyvia that started it can teach it or read its memory.

## The larger model (optional, not recommended)

Neyvia can also run Convai Innovations' Laya English (843 MB, Apache-2.0) for questions outside the browser. On the public
JevBench questions it is better than the small model (138 instead of 114 of 231 right). On the kinds of questions the small
model was trained for it is worse (37% instead of 53%, where guessing gives 32%). It never answers alone either, takes 50 times the space, about 0.1 to 0.3
seconds for each answer, and a Python with `torch`, `transformers` 4 and `safetensors`:

```json
{"architecture": "transformer", "model": "/path/to/laya-english", "python": "/path/to/python"}
```

On a Mac with Apple silicon add `"device": "mps"`: the same answers in less than half the time (128 ms instead of 286).

## Checks

```bash
python3 tools/laya/bench/floor.py ~/.neyvia/laya/laya-small-g3-c2
```

replays 200 public questions and fails when one answer differs from the released model. It needs a Python with `numpy` and
`tiktoken`.
[tools/laya/README.md](../tools/laya/README.md) has the measurements and how to repeat them.

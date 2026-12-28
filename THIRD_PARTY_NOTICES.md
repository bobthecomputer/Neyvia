# Third-party notices

Neyvia ships or learned from the work below. Where a licence needs its text to travel with the code, the
licence file is shipped beside that code (path given). Versions are the ones locked in this source tree
(`package-lock.json`, `uv.lock`, `src-tauri/Cargo.lock`) on 24 December 2026. "Ported idea" means we read the
project and built our own code; no code was copied unless marked "copied code".

Neyvia itself is MIT licensed: see `LICENSE`.

## 1. Code and files from others in this repository

| Name | Upstream | Licence | What Neyvia uses | Licence text |
|---|---|---|---|---|
| browser-use | https://github.com/browser-use/browser-use | MIT (Copyright 2024 Gregor Zunic) | Its licence is kept for earlier versions; no browser-use code is in this tree now | `third_party/browser-use/LICENSE` |
| Laya 0.3.4 | https://github.com/NandhaKishorM/laya | Apache-2.0 (Convai Innovations) | Copied code that runs LAYA, Neyvia's small local model | `tools/laya/laya/LICENSE`, `NOTICE.md` |
| Obscura | https://github.com/h4ckf0r0day/obscura | Apache-2.0 | Headless browser for agents. Only the licence is here; the program is a separate download | `third_party/obscura/LICENSE` |
| tauri-runtime-wry 2.12.2 | https://crates.io/crates/tauri-runtime-wry/2.12.2 | MIT OR Apache-2.0 | Copied code with one Windows change, described in `NEYVIA-PATCH.md` | `third_party/tauri-runtime-wry/LICENSE-MIT`, `LICENSE-APACHE-2.0` |
| tasteskill v2 | https://github.com/Leonxlnx/taste-skill | MIT (Copyright 2026 Leonxlnx) | Adapted scripts and library files | `src/grant_agent/third_party/taste_skill/LICENSE`, `NOTICE.md` |
| crashlink (codec subset) | https://github.com/N3rdL0rd/crashlink | MIT (Copyright 2026 N3rdL0rd) | HashLink bytecode reading | `src/grant_agent/vendor/hashlink_crashlink/LICENSE`, `NOTICE` |
| o200k_base token table | https://github.com/openai/tiktoken | MIT (Copyright 2022 OpenAI, Shantanu Jain) | Counts tokens on this computer without a download | `src/neyvia_cl/o200k_base.LICENSE` |
| pdf.js 5.6.205 | https://github.com/mozilla/pdf.js | Apache-2.0 | PDF viewer | `web/src/neyvia/next/vendor/pdfjs/LICENSE` |
| xterm.js | https://github.com/xtermjs/xterm.js | MIT | Terminal view | `web/src/neyvia/next/vendor/xterm/LICENSE` |
| ts-fsrs 5.4.2 | https://github.com/open-spaced-repetition/ts-fsrs | MIT (Copyright 2026 Open Spaced Repetition) | Review timing in the study app | `apps/scroll-study/www/vendor/ts-fsrs.LICENSE` |
| KaTeX 0.16.22 (parser module) | https://github.com/KaTeX/KaTeX | MIT (Copyright 2013-2020 Khan Academy and other contributors) | Checks formulas in study packs | `scripts/scroll_vendor/package/LICENSE` |
| qrcode 8.2 | https://github.com/lincolnloop/python-qrcode | BSD-3-Clause (Copyright 2011 Lincoln Loop) | QR codes | `scripts/scroll_vendor/python/qrcode-8.2.dist-info/LICENSE` |
| Babylon.js 9.29.0 | https://github.com/BabylonJS/Babylon.js | Apache-2.0 | 3D previews for game work | `scripts/gamedev/vendor/BABYLON-LICENSE.md` |
| glTF Validator 2.0.0-dev.3.10 | https://github.com/KhronosGroup/glTF-Validator | Apache-2.0 | Checks 3D models | `scripts/gamedev/vendor/gltf-validator/LICENSE`, `NOTICES` |
| Inter (font files) | https://github.com/rsms/inter | OFL-1.1 (Copyright 2016 The Inter Project Authors) | Study document template | `templates/latex/neyvia-study/fonts/LICENSE.txt` |
| esbuild 0.28.1 | https://github.com/evanw/esbuild | MIT (Copyright 2020 Evan Wallace) | The unchanged program, which packs the scripts of apps made with Neyvia | `bin/esbuild-LICENSE.md` in the installed backend |
| Earshot 0.2.0 and 1.0.0 | https://github.com/Leonxlnx/earshot | MIT, Copyright (c) 2026 Leon Lin | `tools/earshot/cuda.patch` and `cuda-1.0.patch` change it to use a graphics card, and hold lines of its source. The program itself is a separate download | `tools/earshot/LICENSE` |
| Skills by Leonxlnx, Meng To, Addy Osmani, Ayoub Ghriss, Emil Kowalski, Julien Thibeaut, Jakub Krehel, Miqdad Badjuber | `docs/skills/vendor/` | MIT | Design and writing skills | `LICENSE` in each folder |
| Skills by Anthropic | `docs/skills/vendor/anthropics-skills` | Apache-2.0 | Skills | `LICENSE.txt` in that folder |

## 2. npm packages

127 packages are part of the interface or can be reached from it: 115 MIT, 5 OFL-1.1 (fonts), 4 dual
MIT / Apache-2.0, 2 ISC, 1 0BSD. The licence text of each one that is in the built interface, typefaces included, is in
`web/dist/THIRD_PARTY_LICENSES.txt` in the installed backend. The direct ones:

| Package | Version | Licence | Use |
|---|---|---|---|
| react, react-dom | 19.2.5 | MIT, Meta Platforms | Interface |
| react-markdown, remark-gfm | 10.1.0, 4.0.1 | MIT, Titus Wormer, Espen Hovlandsdal and contributors | Chat text |
| katex | 0.19.1 | MIT, Khan Academy and contributors | Formulas (fonts included) |
| motion | 14.0.0 | MIT, Motion contributors, https://motion.dev | Motion |
| lucide-react | 0.564.0 | ISC, Lucide contributors, https://lucide.dev | Icons |
| @phosphor-icons/react | 2.1.10 | MIT, Phosphor Icons, https://phosphoricons.com | Icons |
| @dnd-kit/core, sortable, utilities | 6.3.1, 10.0.0, 3.2.2 | MIT, Claudéric Demers | Moving parts of the dashboard |
| @fontsource-variable/fraunces, newsreader, inter, geist, geist-mono | 5.3.0 | OFL-1.1, https://fontsource.org | Typefaces (included in the interface) |
| @tauri-apps/api, plugin-notification, plugin-process, plugin-updater | 2.12.4, 2.7.0, 2.3.1, 2.14.1 | Apache-2.0 OR MIT, Tauri Programme | Desktop bridge and updater |
| vite, rolldown-vite, @vitejs/plugin-react | 7.3.8, 7.3.1, 5.2.0 | MIT | Build only |
| tailwindcss, @tailwindcss/vite | 4.2.2 | MIT, Tailwind Labs | Build only |
| @tauri-apps/cli | 2.10.0 | Apache-2.0 OR MIT | Build only |
| typescript, playwright | 5.9.3, 1.61.1 | Apache-2.0, Microsoft | Build and tests only |

## 3. Python packages

Installers include these packages with their own licence files (inside each `*.dist-info` folder).

| Package | Version | Licence |
|---|---|---|
| blake3 | 1.0.9 | CC0-1.0 OR Apache-2.0 |
| certifi | 2026.11.20 | MPL-2.0 (unmodified) |
| comtypes (Windows) | 1.4.15 | MIT |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause |
| ddgs | 9.14.4 | MIT |
| jsonschema | 4.26.0 | MIT |
| numpy | 2.5.4 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| openai-agents | 0.19.4 | MIT |
| pillow | 13.0.0 | MIT-CMU |
| psutil | 7.2.2 | BSD-3-Clause |
| pywin32 (Windows) | 312 | PSF-2.0 |
| pywinpty (Windows) | 3.0.5 | MIT |
| ruamel.yaml | 0.19.1 | MIT |
| scipy | 1.18.1 | BSD-3-Clause |
| tiktoken | 0.14.0 | MIT |
| tomlkit | 0.15.2 | MIT |
| tzdata (Windows) | 2026.6 | Apache-2.0 |
| websockets | 16.1.1 | BSD-3-Clause |
| regex | 2026.9.29 | Apache-2.0 AND CNRI-Python |
| pypdfium2, with PDFium | 5.14.0 | Apache-2.0 OR BSD-3-Clause; PDFium's own notices are in the wheel |
| pypdf | 7.4.2 | BSD-3-Clause |
| playwright, pytest (development only) | 1.61.0, 9.2.0 | Apache-2.0, MIT |

They bring in: annotated-types, anyio, attrs, brotli, charset-normalizer, griffelib, h11, h2, hpack, httpx-sse,
hyperframe, jiter, jsonschema-specifications, mcp, primp, pydantic, pydantic-core, pydantic-settings, PyJWT,
referencing, rpds-py, sniffio, socksio, typing-inspection, urllib3 (MIT or ISC); cffi (MIT-0); click, httpcore, httpx, idna,
lxml, pycparser, python-dotenv, sse-starlette, starlette, uvicorn (BSD); distro, fake-useragent, openai,
python-multipart, requests (Apache-2.0); tqdm (MPL-2.0 AND MIT, unmodified); typing-extensions (PSF-2.0).

## 4. Rust crates in the desktop program

Read from the locked crates with `cargo metadata`: 405 on a Mac, 387 on Windows. All are MIT, Apache-2.0,
BSD-2-Clause, BSD-3-Clause, ISC, Zlib, 0BSD, CC0-1.0, Unlicense, BSL-1.0, Unicode-3.0 or CDLA-Permissive-2.0,
alone or as a choice, except five that are MPL-2.0 and used unmodified: cssparser, cssparser-macros, dtoa-short,
option-ext, selectors. Their source is on https://crates.io.

The effects, texture, art and sprite programs in the backend's `bin/` add rayon, png, jpeg-decoder, serde_json and what
those bring in: all MIT, Apache-2.0, Zlib, 0BSD or Unlicense, alone or as a choice.

The licence texts of all these crates are in `bin/rust-LICENSES.txt` in the installed backend, copied from the crates. A few
crates are published without their licence text; they are named there with the licence they declare and where their source is.

## 5. What the Mac app also contains

The Mac app carries its own Python, Node.js and uv. The rows marked "engine only" are not in the app anyone can build
or download: they are only in a build that was given the local model engine (`scripts/build_mac_app.mjs`, `--engine` and
`--add`). Licence texts are inside the app, under `Contents/Resources`.

| Part | Upstream | Licence | Licence text in the app |
|---|---|---|---|
| CPython 3.13.18, with Tcl/Tk 9 and OpenSSL 3.5 | https://www.python.org | PSF-2.0 (Tcl/Tk: TCL, OpenSSL: Apache-2.0) | `runtime/licenses/CPython.txt` |
| Node.js 24.24.0 and npm | https://nodejs.org | MIT, and Artistic-2.0 for npm | `runtime/licenses/Node.txt` |
| uv 0.14.0 | https://github.com/astral-sh/uv | MIT OR Apache-2.0 | `runtime/licenses/uv-MIT.txt`, `uv-APACHE.txt` |
| Engine only: llama.cpp | https://github.com/ggml-org/llama.cpp | MIT (Copyright 2023-2026 The ggml authors) | `runtime/licenses/llama.cpp.txt` |
| Engine only: Splash 1.9.0, changed by Neyvia | commit `5ec5eb710e54bbb0e46b0c96bffb87dfad9258bd` | Apache-2.0 | `accelerator/splash/LICENSE`, `accelerator/splash/THIRD_PARTY_NOTICES`; the changes are listed in `accelerator/NOTICE.txt` and the `.patch` files beside it |
| Engine only: Python packages of that engine (transformers, tokenizers, huggingface_hub, llguidance, safetensors, numpy, pillow and others) | https://pypi.org | Apache-2.0, MIT, BSD | in each `*.dist-info` folder |
| Engine only: Draft model Qwen4-35B-A3B-DFlash2 | https://huggingface.co/incoai/Qwen4-35B-A3B-DFlash2 | Apache-2.0 | `accelerator/draft/LICENSE` |

The large local model is not part of the app. A person downloads it, and its own licence applies.

## 6. Programs Neyvia downloads or finds, but does not include

Claude Code, Codex, OpenCode, Antigravity, GitHub CLI, Ollama, LM Studio, oMLX, HyperFrames, the REA MCP server
(`rea-agents` 6.5.0, MIT) and the Cua Driver 0.32.0 (https://github.com/trycua/cua, MIT, Copyright 2025 Cua AI, Inc.;
its licence is in `scripts/vendor-research/cua-driver/LICENSE.md`) keep their own licences and terms. Neyvia uses the
person's own copy and account.

GSAP by GreenSock (npm package `gsap`) is not part of Neyvia either. HyperFrames films need it, and the person adds it
themselves with `npm install`. Neyvia then copies `gsap.min.js` from there into the folder of each film it makes. GSAP has
its own licence, which comes with that package: read it before you pass on a film's folder or build a product on it.

LAYA's small model is a separate download too, and its licence text and notice are inside that download. It is made from:

| Part | Upstream | Licence |
|---|---|---|
| Laya English, whose word table Neyvia reduced for the small model | https://huggingface.co/convaiinnovations/laya, revision `1c5edc17a7acd8701df6fc341c0d179f1c62c982`, by Convai Innovations | Apache-2.0 |
| ModernBERT-large, the encoder inside Laya English, and its tokenizer | https://huggingface.co/answerdotai/ModernBERT-large, by Answer.AI, LightOn and others | Apache-2.0 |
| typed-decisions, the questions the small model was trained on; 40 others test it in `tools/laya/bench/floor.json` | https://huggingface.co/datasets/LocalLLaMA/typed-decisions | Apache-2.0 |

## 7. Ported ideas and referenced projects

Ideas only, unless marked. No code copied unless marked.

| Project | URL | License | How Neyvia uses it |
|---|---|---|---|
| T3 Code | https://github.com/pingdotgg/t3code | MIT (Copyright 2026 T3 Tools Inc.) | GitHub approach: token resolver order, ETag / cached PR reads, refresh after push and turn; benchmark in `src/grant_agent/system_audit.py`. If any code is copied, keep the MIT notice with it. |
| HyperFrames | https://github.com/heygen-com/hyperframes | Apache-2.0 (HeyGen) | `apps/hyperframes-studio` hosts the upstream Studio unmodified via the HyperFrames CLI (not vendored). Keep Apache-2.0 notice if redistributed. |
| cool-retro-term | https://github.com/Swordfish90/cool-retro-term | GPL-3.0 | Ideas only for the Terminal theme (scanlines, glow, curvature). No code copied. |
| cool-retro-term-webgl | https://github.com/remojansen/cool-retro-term-webgl | GPL-3.0 | Effect list read only. No code copied. |
| fframes | https://github.com/dmtrKovalenko/fframes | MIT (per repo page; LICENSE file not opened) | Evaluated for the release film. Not vendored. |
| cinetic | by Leonxlnx | MIT | Film skill used for the release film. |
| Remotion | https://github.com/remotion-dev/remotion | Remotion License: free for individuals and small orgs; company license needed for larger for-profit use | Referenced by the cinetic skill and motion scripts. Not in `package.json`. |

## 8. Notes for people who redistribute Neyvia

- Fonts under OFL-1.1 must keep their licence text. The build copies it from each Fontsource package into
  `web/dist/THIRD_PARTY_LICENSES.txt`: keep that file with the interface.
- Packages under MPL-2.0 are used unmodified; a changed copy must be offered in source form.
- cool-retro-term is GPL-3.0. Neyvia uses only ideas from it. Do not copy its shaders or styles.
- Remotion needs a company licence for larger for-profit use. Neyvia does not include it.

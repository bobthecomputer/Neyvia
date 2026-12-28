# Earshot audio evidence for LAYA

Earshot 1.0.0 (upstream `7a7f7c5c70d4a763a1eca4b3666af7c77e313f97`, released 20 Nov 2026) is the default. It installs
beside the older 0.2.0 and never touches it: checkout `.agent_control/earshot/upstream-1.0`, venv `venv-1.0`, CUDA
patch `cuda-1.0.patch` (the 0.2 patch carried forward: upstream 1.0 is still CPU-only). The models stay in the shared
`cache`; 1.0 reads them as local model folders (`EARSHOT_CLAP` / `EARSHOT_AST`, set by `grant_agent.earshot_home`),
so nothing is downloaded and reviews stay offline.

```powershell
./tools/earshot/setup.ps1 -Version 1.0                      # this checkout's .agent_control/earshot
./tools/earshot/setup.ps1 -Version 1.0 -InstallRoot <main checkout>/.agent_control/earshot   # from a worktree
```

Neyvia finds the install with `grant_agent.earshot_home.find(root)`: `NEYVIA_EARSHOT_HOME`, then the service's
`--root`, then this checkout, then the `.agent_control` folder a sealed release sits in. `venv-1.0` wins; the old
`venv` is a fallback that says so. Earshot 1.0 also makes sounds: the `ears.make`, `ears.build`, `ears.designs` and
`ears.recipes` tools (`grant_agent.earshot_sounds`, soundcraft manual) call `earshot make|build|sounds|recipe`.

The rest of this file describes the 0.2 install (`-Version 0.2`), still valid for 1.0 unless noted.

Upstream: https://github.com/Leonxlnx/earshot (MIT, see `LICENSE`: the patches hold lines of its source), pinned at
`972132643583fc0b9a60c6c50983ed7dc1aa55bf` (0.2.0). Upstream is CPU-only.
`cuda.patch` adds explicit opt-in CUDA to CLAP and AST, transferring inputs and
outputs correctly, retaining FP32, separating device caches, and using one-window
batches with a 40% allocator cap. Measurements/front-end DSP still run on CPU.
This is inference, not training or a new LAYA audio model.

After owner approval for installation/model downloads:

```powershell
./tools/earshot/setup.ps1 -DownloadModels
$env:PYTHONPATH = "$PWD/src"
./.agent_control/earshot/venv/Scripts/python.exe -m grant_agent.laya_audio_review media.mp4 --device cuda --out receipt.json
python scripts/laya_video_describe.py media.mp4 --audio-review describe --audio-device cuda --json combined.json
```

The setup inherits the existing CUDA runtime through an isolated venv; it does not
modify its parent environment, global Python, MCP settings, or public services.
Models and install live under ignored `.agent_control/earshot/`. Reviews are offline.
Model snapshots use plain local directories, not Windows symlinks. The loader
uses those directories without changing the upstream logical model IDs.
The worker checks Phonon/Qwen health before loading weights and at each GPU batch.
Active CUDA ASR, unknown health, missing weights, or unavailable CUDA block review;
they never trigger CPU fallback. Through the LAYA wrapper the guard follows
Neyvia's configured speech-engine origins. It never stops or restarts ASR.
Health probes allow three seconds: Windows may take about two seconds to report
a refused loopback connection. Refusal admits review; timeout still blocks it.
On Windows, each GPU batch first reads the native IPv4/IPv6 listener tables, so
closed ports do not incur that TCP retry delay. There is no cached permission.
Loading speech engines with an unknown/null device also retain GPU priority.

Receipt contract: input SHA-256, segment bounds, mode, patch SHA-256, model IDs,
actual parameter devices, precision, elapsed time, GPU peak allocated bytes, and
Earshot evidence. Blocked runs exit 1 and save a blocked receipt. Device identity
does not imply CPU/GPU score equivalence; CUDA numerical parity is not yet calibrated.
`describe`, `timeline`, and `critique` are evidence, not universal aesthetic approval.
The existing LAYA visual description is unchanged unless `--audio-review` is given.
No native tool registration or running service capability is claimed by this adapter.

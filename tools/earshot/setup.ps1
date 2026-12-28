param(
    [string]$BasePython = (Join-Path $HOME 'miniforge3/envs/whisper/python.exe'),
    # 1.0 (default) installs beside the older 0.2 and never touches it: its own checkout and venv.
    [ValidateSet('1.0', '0.2')]
    [string]$Version = '1.0',
    [switch]$DownloadModels,
    # The install folder; by default <this checkout>/.agent_control/earshot. A worktree passes the live one.
    [string]$InstallRoot = ''
)
# Windows PowerShell reports native progress/warnings as error records. Judge native
# commands by their exit code below, not by whether they wrote to stderr.
$ErrorActionPreference = 'Continue'
$root = (Resolve-Path (Join-Path $PSScriptRoot '../..') -ErrorAction Stop).Path
$install = if ($InstallRoot) { $InstallRoot } else { Join-Path $root '.agent_control/earshot' }
if ($Version -eq '1.0') {
    $source = Join-Path $install 'upstream-1.0'
    $venv = Join-Path $install 'venv-1.0'
    $revision = '7a7f7c5c70d4a763a1eca4b3666af7c77e313f97'
    $patch = Join-Path $PSScriptRoot 'cuda-1.0.patch'
    # Making sounds needs only the base install; listening, measuring and pictures need these extras (no MCP server).
    $extras = '[listen,measure,images]'
} else {
    $source = Join-Path $install 'upstream'
    $venv = Join-Path $install 'venv'
    $revision = '972132643583fc0b9a60c6c50983ed7dc1aa55bf'
    $patch = Join-Path $PSScriptRoot 'cuda.patch'
    $extras = ''
}
$python = Join-Path $venv 'Scripts/python.exe'
if (!(Test-Path -LiteralPath $BasePython)) { throw 'Supply an existing CUDA-enabled Python with -BasePython. No global runtime will be installed.' }
if (!(Test-Path -LiteralPath $source)) {
    $existing = Join-Path $install 'upstream'
    if ($Version -eq '1.0' -and (Test-Path -LiteralPath (Join-Path $existing '.git'))) {
        # A local clone of the 0.2 checkout (already fetched to 1.0) avoids a network clone and leaves 0.2 as it is.
        git clone --quiet --no-checkout $existing $source
    } else {
        git clone https://github.com/Leonxlnx/earshot.git $source
    }
    if ($LASTEXITCODE) { throw 'Earshot clone failed' }
    git -C $source cat-file -e "$revision^{commit}" 2>$null
    if ($LASTEXITCODE) { git -C $source fetch --quiet https://github.com/Leonxlnx/earshot.git $revision }
    git -C $source checkout --quiet --detach $revision
    if ($LASTEXITCODE) { throw 'Earshot revision checkout failed' }
}
if ((git -C $source rev-parse HEAD) -ne $revision) { throw 'Earshot source revision differs; preserve it and reconcile manually' }
git -C $source apply --reverse --check $patch 2>$null
if ($LASTEXITCODE) {
    git -C $source apply --check $patch
    if ($LASTEXITCODE) { throw 'CUDA patch conflicts with existing source; no overwrite attempted' }
    git -C $source apply $patch
    if ($LASTEXITCODE) { throw 'CUDA patch failed' }
}
if (!(Test-Path -LiteralPath $python)) {
    & $BasePython -m venv --system-site-packages $venv
    if ($LASTEXITCODE) { throw 'Isolated venv creation failed' }
}
& $python -m pip install --disable-pip-version-check --no-build-isolation -e "$source$extras"
if ($LASTEXITCODE) { throw 'Earshot dependency installation failed' }
if ($DownloadModels) {
    $env:EARSHOT_HOME = Join-Path $install 'cache'
    # Plain HTTPS is resumable and avoids stalled Xet transfers on this Windows host.
    $env:HF_HUB_DISABLE_XET = '1'
    $env:HF_HUB_DOWNLOAD_TIMEOUT = '60'
    @'
from huggingface_hub import model_info, snapshot_download
from earshot import config
import os
for model in ('laion/larger_clap_general', 'MIT/ast-finetuned-audioset-10-10-0.4593'):
    names = [s.rfilename for s in model_info(model).siblings]
    weights = 'model.safetensors' if 'model.safetensors' in names else 'pytorch_model.bin'
    local = os.path.join(config.HOME, 'models', model.replace('/', '--'))
    snapshot_download(model, cache_dir=config.HF_CACHE, local_dir=local,
                      allow_patterns=['*.json', '*.txt', weights], max_workers=1, etag_timeout=15)
    print('Cached:', model, weights, flush=True)
'@ | & $python -
    if ($LASTEXITCODE) { throw 'Model download incomplete; do not claim review is ready' }
}
& $python -I -m earshot --version
if ($LASTEXITCODE) { throw 'Earshot does not answer --version' }
Write-Output "Earshot $Version source and isolated environment ready: $python"

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path -LiteralPath 'local/vendor/ace-step')) {
    git clone https://github.com/ace-step/ACE-Step.git local/vendor/ace-step
    if ($LASTEXITCODE -ne 0) { throw 'Clone failed' }
    git -C local/vendor/ace-step checkout 1bee4c9f5b43e30995f8d4d33b3919197ce1bd68
}
if (-not (Test-Path -LiteralPath 'local/music-env/Scripts/python.exe')) {
    py -3.11 -m venv local/music-env
}
& 'local/music-env/Scripts/python.exe' -m pip install torch==2.6.0 torchvision==0.21.0 torchaudio==2.6.0 --index-url https://download.pytorch.org/whl/cu124
if ($LASTEXITCODE -ne 0) { throw 'CUDA PyTorch install failed' }
& 'local/music-env/Scripts/python.exe' -m pip install -r local/vendor/ace-step/requirements.txt -c scripts/music-constraints.txt
if ($LASTEXITCODE -ne 0) { throw 'Music dependencies failed' }
& 'local/music-env/Scripts/python.exe' -m pip install --no-deps -e local/vendor/ace-step
if ($LASTEXITCODE -ne 0) { throw 'ACE-Step install failed' }
& '.venv/Scripts/python.exe' scripts/prepare_music.py

param([string]$PythonExe = '', [switch]$IncludeTests)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
    if ($PythonExe) {
        & $PythonExe -m venv .venv
    } else {
        py -3.11 -m venv .venv
    }
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.11 venv failed' }
}
& '.venv/Scripts/python.exe' -m pip install -r requirements.lock.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
& '.venv/Scripts/python.exe' -m pip install --no-deps -e .
if ($LASTEXITCODE -ne 0) { throw 'Project installation failed' }
if ($IncludeTests) {
    & '.venv/Scripts/python.exe' -m pip install 'pytest==8.4.2'
    if ($LASTEXITCODE -ne 0) { throw 'Test dependency installation failed' }
}
if (-not (Test-Path -LiteralPath 'config.yaml')) {
    Copy-Item -LiteralPath 'config.example.yaml' -Destination 'config.yaml'
}
& '.venv/Scripts/python.exe' -m karton_motion doctor

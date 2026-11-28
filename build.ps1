$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    if (!(Test-Path '.venv/Scripts/python.exe')) {
        py -3.14 -m venv .venv
        if ($LASTEXITCODE) { throw 'Python 3.14 x64 is required for the build.' }
    }
    $python = '.\.venv\Scripts\python.exe'
    & $python -m pip install -r requirements-lock.txt
    if ($LASTEXITCODE) { throw 'Dependency installation failed.' }
    & $python tools/prepare_build.py
    if ($LASTEXITCODE) { throw 'Could not prepare the offline catalog.' }
    & $python -m PyInstaller --noconfirm --log-level WARN --distpath build/staging Fieldwork.spec
    if ($LASTEXITCODE) { throw 'PyInstaller failed.' }
    & $python tools/package_release.py --bundle build/staging/Fieldwork
    if ($LASTEXITCODE) { throw 'Could not assemble portable distribution.' }
} finally { Pop-Location }


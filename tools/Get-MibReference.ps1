$ErrorActionPreference='Stop'
$project=Split-Path $PSScriptRoot -Parent
$referenceDir=Join-Path $project '.tools/libsmi'
New-Item -ItemType Directory -Force $referenceDir | Out-Null
$archive=Join-Path $referenceDir 'libsmi-0.5.0.pkg.tar.zst'
Invoke-WebRequest -ErrorAction Stop -Uri 'https://mirror.msys2.org/mingw/mingw64/mingw-w64-x86_64-libsmi-0.5.0-1-any.pkg.tar.zst' -OutFile $archive
if ((Get-FileHash $archive -Algorithm SHA256).Hash -ne 'C7EDFD25D383C7D4E2500CF592B12F2B70665BFAD5227C697038EE802FB7A1D9') {
    throw 'libsmi checksum mismatch.'
}
$python=Join-Path $project '.venv/Scripts/python.exe'
& $python -c 'import sys,tarfile; archive=tarfile.open(sys.argv[1],"r:zst"); archive.extractall(sys.argv[2],filter="data"); archive.close()' $archive $referenceDir
if ($LASTEXITCODE) { throw 'Could not unpack the reference parser.' }
Write-Output (Join-Path $referenceDir 'mingw64/bin/smidump.exe')

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$dest = New-Item -ItemType Directory -Path (Join-Path $root 'release/qt-sources') -Force
foreach ($line in (Get-Content (Join-Path $root 'legal/qt-sources.sha256'))) {
    $hash, $name = $line -split '\s+', 2
    $out = Join-Path $dest $name
    if ((Test-Path -LiteralPath $out) -and ((Get-FileHash -LiteralPath $out).Hash -eq $hash)) { continue }
    if ($name -eq 'pyside-setup-6.12.0.tar.xz') {
        $url = 'https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.0-src/pyside-setup-everywhere-src-6.12.0.tar.xz'
    } else {
        $module = $name.Split('-')[0]
        $url = "https://codeload.github.com/qt/$module/tar.gz/refs/tags/v6.12.0"
    }
    $tmp = "$out.partial"
    Invoke-WebRequest -ErrorAction Stop -Uri $url -OutFile $tmp
    if ((Get-FileHash -LiteralPath $tmp).Hash -ne $hash) { throw "SHA-256 mismatch for $name" }
    Move-Item -LiteralPath $tmp -Destination $out -Force
    Write-Output $name
}

<#
  Builds the Windows app: dist\LightForge\LightForge.exe, LightForge-portable.zip and, when Inno Setup
  is installed, LightForge-Setup.exe.

  Run from the repository root:   powershell -ExecutionPolicy Bypass -File packaging\build.ps1

  Needs Python 3.12 and Node on PATH. Output goes OUTSIDE the repository by default, because the
  repository may live in a OneDrive folder and about 400 MB of build files would sync and lock.
#>
param(
    [string]$OutDir = "C:\LightForge-build",
    [switch]$SkipZip
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
New-Item -ItemType Directory -Force $OutDir | Out-Null

Write-Host "== 1/5 Web UI" -ForegroundColor Cyan
# Build from a copy outside the repository: `npm ci` deletes node_modules, which fails while a dev
# server holds files in it, and a OneDrive-synced node_modules is slow and fragile anyway.
$src = "$OutDir\frontend-src"
robocopy "$root\frontend" $src /MIR /XD node_modules dist .vite /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "could not copy the frontend sources" }
Push-Location $src
npm ci
if ($LASTEXITCODE) { throw "npm ci failed" }
Remove-Item Env:VITE_API_URL -ErrorAction SilentlyContinue   # unset: a production build calls the server it came from
npx vite build --outDir "$OutDir\web" --emptyOutDir
if ($LASTEXITCODE) { throw "vite build failed" }
Pop-Location

Write-Host "== 2/5 Clean build environment" -ForegroundColor Cyan
$venv = "$OutDir\venv"
if (-not (Test-Path "$venv\Scripts\python.exe")) { python -m venv $venv }
& "$venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
& "$venv\Scripts\python.exe" -m pip install --quiet -r "$root\backend\requirements.txt" pyinstaller
if ($LASTEXITCODE) { throw "pip install failed" }

Write-Host "== 3/5 PyInstaller" -ForegroundColor Cyan
$env:LIGHTFORGE_WEB_DIST = "$OutDir\web"
& "$venv\Scripts\python.exe" -m PyInstaller "$root\packaging\lightforge.spec" --noconfirm --clean `
    --distpath "$OutDir\dist" --workpath "$OutDir\work"
if ($LASTEXITCODE) { throw "PyInstaller failed" }
$app = "$OutDir\dist\LightForge"
Write-Host ("   app folder: {0:N0} MB" -f ((Get-ChildItem $app -Recurse | Measure-Object Length -Sum).Sum / 1MB))

Write-Host "== 4/5 Portable zip" -ForegroundColor Cyan
if (-not $SkipZip) {
    $zip = "$OutDir\LightForge-portable.zip"
    if (Test-Path $zip) { Remove-Item $zip }
    Compress-Archive -Path $app -DestinationPath $zip -CompressionLevel Optimal
    Write-Host ("   {0}  ({1:N0} MB)" -f $zip, ((Get-Item $zip).Length / 1MB))
}

Write-Host "== 5/5 Installer" -ForegroundColor Cyan
$version = (Select-String -Path "$root\backend\app\__init__.py" -Pattern '__version__ = "(.+)"').Matches[0].Groups[1].Value
$iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $iscc) {
    foreach ($p in "$env:ProgramFiles\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") {
        if (Test-Path $p) { $iscc = $p; break }
    }
}
if ($iscc) {
    & $iscc "/DAppVersion=$version" "/DSourceDir=$app" "/O$OutDir\installer" "$root\packaging\installer.iss"
    if ($LASTEXITCODE) { throw "Inno Setup failed" }
    Write-Host "   $OutDir\installer\LightForge-Setup.exe"
} else {
    Write-Host "   Inno Setup not found: skipped. Install it (winget install JRSoftware.InnoSetup) and run again." -ForegroundColor Yellow
}
Write-Host "Done. Try it:  $app\LightForge.exe" -ForegroundColor Green

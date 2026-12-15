<#
.SYNOPSIS
Build the SolidSeas Viewer preview as one Windows executable, dist\SolidSeasViewer.exe, or
with -OneFolder as a folder, dist\SolidSeasViewer.

.DESCRIPTION
Installs the library's dependencies and the "build" extra of pyproject.toml
(PySide6-Essentials, PyInstaller and truststore) into the virtual environment
you name, at the exact versions and file hashes in requirements\build-windows.txt,
then runs PyInstaller on packaging\SolidSeasViewer.spec from the repository
root. pip refuses any file whose hash is not in that list, so the executable
bundles only what the list names; scripts/lock-build-deps.sh writes the list
(docs/guide/building.md says how to update it). The project itself is not installed into
the environment: the spec reads the sources from src\. Build output goes to build\pyinstaller and dist\, which
Git ignores.

.PARAMETER Venv
The virtual environment to build with, for example .venv. It must exist, made from a
64-bit Python 3.12 from python.org (its installer or its NuGet package "python") or from
actions/setup-python: the executable carries Python's libffi, whose terms must be in that
Python's LICENSE.txt, and the script stops first when they are not (uv's own Python has a
shorter LICENSE.txt).

.PARAMETER SkipInstall
Build with what the environment already has.

.PARAMETER OneFolder
Build the one-folder form instead of the single executable: dist\SolidSeasViewer\ holding
SolidSeasViewer.exe, with its libraries and licence texts as plain files in its _internal
folder. It starts faster, and it is what scripts\build-installer.ps1 packs into the installer.
The single executable is not built by the same run.

.PARAMETER Lite
Build SolidSeas Viewer Lite (docs\LITE.md) instead: dist\SolidSeasViewerLite\ holding
SolidSeasViewerLite.exe, the one-folder form only, without the parts Lite leaves out. It
cannot be combined with -WithExtensions or -WithBridge: Lite carries neither.

.PARAMETER WithExtensions
First build the extension packages with scripts\build-extensions.ps1 (into
dist\extensions), so the viewer built here accepts them, and write
dist\SHA256SUMS.txt for the viewer and the packages: what a release publishes.

.PARAMETER FfmpegFolder
With -WithExtensions: the folder holding an LGPL ffmpeg.exe for the video package.

.PARAMETER FfmpegSource
With -WithExtensions: where the exact source of that ffmpeg build is, which the video package
carries (scripts\build-extensions.ps1).

.PARAMETER SolidCraftZip
With -WithExtensions: SolidCraft's portable zip of the release build-extensions.ps1 pins,
already downloaded, so it is not downloaded again.

.PARAMETER WithBridge
Also build the bridge program beside the viewer, dist\SolidSeas.SwBridge.exe,
with scripts\build-bridge.ps1 (needs SOLIDWORKS installed): the layout from
before the CAD Bridge was a package. A source checkout finds the bridge in dist;
the packaged viewer runs only the CAD Bridge package's bridge, never one beside it.

.EXAMPLE
scripts\build-viewer.ps1 -Venv .venv
#>
param(
    [Parameter(Mandatory = $true)][string]$Venv,
    [switch]$SkipInstall,
    [switch]$OneFolder,
    [switch]$Lite,
    [switch]$WithExtensions,
    [string]$FfmpegFolder = '',
    [string]$FfmpegSource = '',
    [string]$SolidCraftZip = '',
    [switch]$WithBridge
)

$ErrorActionPreference = "Stop"
if ($Lite) {
    if ($WithExtensions -or $WithBridge) { throw "SolidSeas Viewer Lite carries no extension packages and no bridge" }
    $OneFolder = [switch]$true
}
$name = if ($Lite) { "SolidSeasViewerLite" } else { "SolidSeasViewer" }
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path (Resolve-Path $Venv) "Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "No Python in that environment: $python"
}

# The executable carries libffi from the Python the environment was made from, and
# packaging\SolidSeasViewer.spec refuses to build it unless that Python's LICENSE.txt has
# libffi's terms. Say so, and which Python has them, before anything is installed.
$ErrorActionPreference = "Continue"
$basePrefix = (& $python -c "import sys; print(sys.base_prefix)" | Out-String).Trim()
$ErrorActionPreference = "Stop"
$pythonLicence = Join-Path $basePrefix "LICENSE.txt"
if (-not $basePrefix -or -not (Test-Path -LiteralPath $pythonLicence -PathType Leaf) -or
    -not (Select-String -LiteralPath $pythonLicence -Pattern "libffi" -SimpleMatch -Quiet)) {
    throw ("The Python this environment was made from ($basePrefix) has no terms for libffi in its " +
        "LICENSE.txt, and the executable carries libffi. Make the environment again from a 64-bit " +
        "Python 3.12 from python.org: its installer, or its NuGet package (nuget install python " +
        "-Version 3.12.10, then tools\python.exe -m venv), or actions/setup-python on a runner. " +
        "A Python installed by uv has a shorter LICENSE.txt (docs\guide\building.md).")
}

Push-Location $root
try {
    # pip and PyInstaller log to standard error. Windows PowerShell turns those lines
    # into errors when output is redirected, so native commands are judged by their
    # exit codes alone.
    $ErrorActionPreference = "Continue"
    if (-not $SkipInstall) {
        # Every package the executable bundles, at an exact version and checked against its
        # recorded hashes, from wheels only, so nothing is built from source on the way.
        $lock = Join-Path $root "requirements\build-windows.txt"
        & $python -m pip install --disable-pip-version-check --require-hashes --no-deps `
            --only-binary ":all:" -r $lock
        if ($LASTEXITCODE -ne 0) { throw "pip could not install the locked requirements in $lock" }
    }
    if ($WithExtensions) {
        $ErrorActionPreference = "Stop"
        & (Join-Path $PSScriptRoot "build-extensions.ps1") -Venv $Venv -FfmpegFolder $FfmpegFolder -FfmpegSource $FfmpegSource -SolidCraftZip $SolidCraftZip
        $ErrorActionPreference = "Continue"
    }
    # The spec reads SOLIDSEAS_ONE_FOLDER to choose the one-folder build, and
    # SOLIDSEAS_EDITION=lite to build SolidSeas Viewer Lite.
    $savedOneFolder = $env:SOLIDSEAS_ONE_FOLDER
    $savedEdition = $env:SOLIDSEAS_EDITION
    if ($OneFolder) { $env:SOLIDSEAS_ONE_FOLDER = '1' } else { $env:SOLIDSEAS_ONE_FOLDER = $null }
    if ($Lite) { $env:SOLIDSEAS_EDITION = 'lite' } else { $env:SOLIDSEAS_EDITION = $null }
    try {
        & $python -m PyInstaller packaging\SolidSeasViewer.spec --noconfirm --clean `
            --distpath dist --workpath build\pyinstaller
        if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
    }
    finally {
        $env:SOLIDSEAS_ONE_FOLDER = $savedOneFolder
        $env:SOLIDSEAS_EDITION = $savedEdition
    }
}
finally {
    $ErrorActionPreference = "Stop"
    Pop-Location
}

if ($OneFolder) {
    $folder = Join-Path $root "dist\$name"
    $exe = Get-Item (Join-Path $folder "$name.exe")
    if (-not (Test-Path -LiteralPath (Join-Path $folder "_internal\licenses\BUNDLED-FILES.txt"))) {
        throw "The one-folder build has no _internal\licenses\BUNDLED-FILES.txt"
    }
    $size = (Get-ChildItem -LiteralPath $folder -Recurse -File | Measure-Object -Property Length -Sum).Sum
    "Built {0} ({1:N1} MB in all)" -f $folder, ($size / 1MB)
}
else {
    $exe = Get-Item (Join-Path $root "dist\SolidSeasViewer.exe")
    "Built {0} ({1:N1} MB)" -f $exe.FullName, ($exe.Length / 1MB)
}
if ($WithExtensions) {
    $files = @($exe) + @(Get-ChildItem -LiteralPath (Join-Path $root "dist\extensions") -Filter "*.zip" | Sort-Object Name)
    $sums = foreach ($f in $files) {
        $name = if ($f.Name -like "*.zip") { "extensions/" + $f.Name } elseif ($OneFolder) { "SolidSeasViewer/" + $f.Name } else { $f.Name }
        "{0}  {1}" -f (Get-FileHash -Algorithm SHA256 -LiteralPath $f.FullName).Hash.ToLower(), $name
    }
    # LF line ends, so sha256sum -c reads the list on Linux and macOS too
    Set-Content -LiteralPath (Join-Path $root "dist\SHA256SUMS.txt") -Value ((@($sums) -join "`n") + "`n") -NoNewline -Encoding ASCII
    "Wrote dist\SHA256SUMS.txt for the viewer and {0} package(s)" -f ($files.Count - 1)
}
if ($WithBridge) {
    # Beside the executable. A source checkout finds the one in dist; the packaged viewer runs only the package's.
    $bridgeFolder = if ($OneFolder) { Join-Path $root "dist\SolidSeasViewer" } else { Join-Path $root "dist" }
    & (Join-Path $PSScriptRoot "build-bridge.ps1") -OutputFolder $bridgeFolder
}

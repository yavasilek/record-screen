param(
    [switch] $SkipInstall
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
Set-Location -LiteralPath $ProjectRoot

$VersionFile = Join-Path $ProjectRoot "VERSION"
$Version = (Get-Content -Raw -LiteralPath $VersionFile).Trim()
if ($Version -notmatch '^[0-9]+\.[0-9]+\.[0-9]+$') {
    throw "Expected a numeric X.Y.Z in VERSION"
}

$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $VenvPython -PathType Leaf)) {
    throw "Local .venv not found. Run RecordScreen.bat once before building."
}

if (-not $SkipInstall) {
    & $VenvPython -I -m pip install --disable-pip-version-check --quiet -r requirements.txt -r requirements-dev.txt
    if ($LASTEXITCODE -ne 0) { throw "Failed to install requirements" }
}

& $VenvPython -E -s -m pytest -q
if ($LASTEXITCODE -ne 0) { throw "Tests failed" }

$ReleaseName = "RecordScreen-v$Version"
$ReleaseRoot = Join-Path $ProjectRoot "dist\$ReleaseName"
$WorkPath = Join-Path $ProjectRoot "build\pyinstaller"
$SpecPath = Join-Path $ProjectRoot "build\spec"
$StagePath = Join-Path $ProjectRoot "build\portable"
New-Item -ItemType Directory -Force -Path $StagePath, $WorkPath, $SpecPath | Out-Null

# Use exactly the same pinned executable as source mode.
$RelativePath = & $VenvPython -E -s -c 'from screen_recorder.ffmpeg_manager import ensure_ffmpeg, PROJECT_ROOT; print(ensure_ffmpeg().relative_to(PROJECT_ROOT))'
if ($LASTEXITCODE -ne 0) { throw "FFmpeg verification failed" }
$FfmpegPath = Join-Path $ProjectRoot $RelativePath
$FfmpegBinary = "$FfmpegPath;tools\ffmpeg\bin"
$FfmpegLicense = Join-Path (Split-Path -Parent (Split-Path -Parent $FfmpegPath)) "LICENSE"
$IconPath = Join-Path $StagePath "RecordScreen.ico"
& $VenvPython -E -s -c 'import sys; from screen_recorder.tray import _create_icon_image; _create_icon_image().save(sys.argv[1])' $IconPath
if ($LASTEXITCODE -ne 0) { throw "Failed to create application icon" }

& $VenvPython -E -s -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --noupx `
    --windowed `
    --name RecordScreen `
    --icon $IconPath `
    --distpath $StagePath `
    --workpath $WorkPath `
    --specpath $SpecPath `
    --add-data "$VersionFile;." `
    --add-data "$FfmpegLicense;tools\ffmpeg" `
    --add-binary $FfmpegBinary `
    --collect-data soundcard `
    --hidden-import soundcard.mediafoundation `
    --hidden-import cffi `
    --exclude-module PIL.ImageMath `
    --exclude-module PIL._imagingmath `
    record_screen_gui.py

if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }

$ExePath = Join-Path $StagePath "RecordScreen.exe"
if (-not (Test-Path -LiteralPath $ExePath -PathType Leaf)) {
    throw "Portable executable was not created"
}
$StagedZip = Join-Path $StagePath "$ReleaseName.zip"
Write-Host "Testing the portable executable offline..."
$Check = Start-Process -FilePath $ExePath -ArgumentList "--self-test" -WindowStyle Hidden -PassThru -Wait
$CheckCode = $Check.ExitCode
$Check.Dispose()
if ($CheckCode -ne 0) {
    throw "Portable self-test failed with exit code $CheckCode"
}
& $VenvPython -I (Join-Path $PSScriptRoot "package_portable.py") $ExePath $StagedZip
if ($LASTEXITCODE -ne 0) { throw "Portable archive verification failed" }

# Only replace build products. Rebuilding must retain recordings and settings.
function Publish-PortableFile([string] $Source, [string] $Target) {
    if (Test-Path -LiteralPath $Target -PathType Leaf) {
        [System.IO.File]::Replace($Source, $Target, [NullString]::Value)
    } else {
        [System.IO.File]::Move($Source, $Target)
    }
}

New-Item -ItemType Directory -Force -Path $ReleaseRoot | Out-Null
$PublishedExe = Join-Path $ReleaseRoot "RecordScreen.exe"
$ZipPath = Join-Path $ProjectRoot "dist\$ReleaseName.zip"
Publish-PortableFile $ExePath $PublishedExe
Publish-PortableFile $StagedZip $ZipPath
Write-Host "Portable release created:"
Write-Host $PublishedExe
Write-Host $ZipPath

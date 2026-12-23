param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]] $AppArgs
)

$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$ProjectRoot = $PSScriptRoot
Set-Location -LiteralPath $ProjectRoot

$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$VenvPythonw = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"

function Invoke-BasePython {
    param(
        [Parameter(Mandatory = $true)]
        [string[]] $Arguments
    )

    # Windows PowerShell can return multiple applications when PATH has several Pythons.
    $python = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($python) {
        & $python.Path -X utf8 -E -s @Arguments
    } else {
        $py = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if (-not $py) {
            throw "Python was not found. Install Python 3.11+."
        }
        & $py.Path -3 -X utf8 -E -s @Arguments
    }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

# Help does not need a virtualenv, network or a GUI.
if ($AppArgs.Count -eq 1 -and $AppArgs[0] -in @("-h", "--help")) {
    if (Test-Path -LiteralPath $VenvPython -PathType Leaf) {
        & $VenvPython -X utf8 -E -s -m screen_recorder.app --help
        exit $LASTEXITCODE
    }
    Invoke-BasePython -Arguments @("-m", "screen_recorder.app", "--help")
    exit 0
}

if (-not (Test-Path -LiteralPath $VenvPython -PathType Leaf)) {
    Write-Host "Creating local Python environment..."
    Invoke-BasePython -Arguments @("-I", "-m", "venv", ".venv")
}

$Stamp = Join-Path $ProjectRoot ".venv\recordscreen-requirements.sha256"
$RequirementsHash = (Get-FileHash -LiteralPath "requirements.txt" -Algorithm SHA256).Hash
$Packages = Get-Item -LiteralPath ".venv\Lib\site-packages"
if (-not (Test-Path -LiteralPath $Stamp -PathType Leaf) -or
    ([string](Get-Content -LiteralPath $Stamp -Raw)).Trim() -ne $RequirementsHash -or
    $Packages.LastWriteTimeUtc -gt (Get-Item -LiteralPath $Stamp).LastWriteTimeUtc) {
    Write-Host "Checking dependencies..."
    & $VenvPython -I -m pip install --disable-pip-version-check --quiet -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw "Failed to install dependencies" }
    Set-Content -LiteralPath $Stamp -Value $RequirementsHash -Encoding Ascii
}

if ($AppArgs.Count -eq 0 -and (Test-Path -LiteralPath $VenvPythonw -PathType Leaf)) {
    Start-Process -FilePath $VenvPythonw -ArgumentList @("-X", "utf8", "-E", "-s", "-m", "screen_recorder.app") -WorkingDirectory $ProjectRoot
    exit 0
}

& $VenvPython -X utf8 -E -s -m screen_recorder.app @AppArgs
exit $LASTEXITCODE

<#
.SYNOPSIS
    Build FinTrack Local into a single Windows executable (work package S56).

.DESCRIPTION
    Runs PyInstaller over packaging/fintrack.spec and then checks the
    things a successful build does not prove.

    A PyInstaller build that exits zero has proved that it collected
    some files. It has not proved that the executable starts, that the
    SQLCipher DLL came with it, or that a database can be created and
    reopened - and those are exactly the three ways this application's
    build breaks. Each one is checked here, by running the built
    executable rather than by inspecting it.

    The smoke check runs the real binary with --self-check, which
    creates an encrypted database in a temporary folder, writes a row,
    closes it, reopens it with the same passphrase and reads the row
    back. If that passes on a machine with no Python, the build is
    good.

.PARAMETER SkipChecks
    Build without the verification. For iterating on the spec only -
    never for anything anybody else will run.

.EXAMPLE
    .\packaging\build.ps1
#>

[CmdletBinding()]
param(
    [switch]$SkipChecks
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$root = Split-Path -Parent $PSScriptRoot
$spec = Join-Path $PSScriptRoot 'fintrack.spec'
$dist = Join-Path $root 'dist'
$exe = Join-Path $dist 'FinTrack Local.exe'

function Write-Step {
    param([string]$Message)
    Write-Output ''
    Write-Output "=== $Message"
}

# --- 1. The toolchain ------------------------------------------------------

Write-Step 'Checking the toolchain'

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    throw "No virtual environment at $python. Create one and run: pip install -e `".[dev]`" pyinstaller"
}

& $python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw 'PyInstaller is not installed in the virtual environment. Run: pip install pyinstaller'
}

# The DLL this build is most likely to drop. Checking it here turns a
# confusing runtime failure into a sentence before the build starts.
& $python -c "from sqlcipher3 import dbapi2; print(dbapi2.sqlite_version)" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw 'sqlcipher3 does not import in this environment, so no build from it could work. Run: pip install sqlcipher3-wheels'
}

# --- 2. The build ----------------------------------------------------------

Write-Step 'Building'

if (Test-Path $dist) { Remove-Item -Recurse -Force $dist }
$work = Join-Path $root 'build'
if (Test-Path $work) { Remove-Item -Recurse -Force $work }

# PyInstaller writes its progress to stderr. With ErrorActionPreference
# set to Stop, PowerShell turns any stderr line from a native command
# into a terminating error - so a perfectly good build fails on its own
# log output. The exit code is the thing to believe.
$previous = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try {
    & $python -m PyInstaller --clean --noconfirm --distpath $dist --workpath $work $spec
} finally {
    $ErrorActionPreference = $previous
}
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }

if (-not (Test-Path $exe)) { throw "PyInstaller reported success but produced no $exe" }

$megabytes = [math]::Round((Get-Item $exe).Length / 1MB, 1)
Write-Output "Built $exe ($megabytes MB)"

if ($megabytes -gt 300) {
    # Not fatal, but it means something large came along that should
    # not have - QtWebEngine is the usual answer.
    Write-Warning "That is larger than expected. Check the excludes in fintrack.spec."
}

if ($SkipChecks) {
    Write-Output 'Checks skipped. Do not ship this.'
    exit 0
}

# --- 3. What a successful build does not prove -----------------------------

Write-Step 'Checking the executable actually works'

# The executable is windowed, so it has no stdout and does not hand an
# exit code back to this shell - calling it with `&` and reading
# $LASTEXITCODE returns nothing at all, which is indistinguishable from
# success and is how this script first reported a check it never made.
# Start-Process -Wait -PassThru gets the code; the report file carries
# the detail.
$report = Join-Path $env:TEMP 'fintrack-self-check.txt'
if (Test-Path $report) { Remove-Item -Force $report }

$process = Start-Process -FilePath $exe -ArgumentList '--self-check' -Wait -PassThru
$checkCode = $process.ExitCode

if (-not (Test-Path $report)) {
    throw "The executable did not write $report. It exited with code $checkCode, which usually means it could not start at all - a missing DLL, most often SQLCipher's. See collect_dynamic_libs in fintrack.spec."
}

$checkOutput = Get-Content $report
Write-Output $checkOutput

if ($checkCode -ne 0 -or -not ($checkOutput -contains 'RESULT: PASS')) {
    throw "The built executable failed its self-check. This is the failure a build that 'succeeded' usually has: the SQLCipher DLL did not come with it. See collect_dynamic_libs in fintrack.spec."
}

Write-Step 'Done'
Write-Output @"
$exe is built and passed its self-check on this machine.

What that does NOT prove, and what nobody has done yet:

  * That it runs on a machine with no Python installed. This machine
    has Python; the executable may be finding something from it. Copy
    the file to a clean Windows machine, run it, and complete the
    onboarding path. That is the acceptance criterion in
    docs/BUILD_PLAN.md for S56 and it is still open.

  * That SmartScreen lets it start. The binary is unsigned - code
    signing is out of scope for S56 - so the first person to run it
    will see a warning and have to click through it.
"@

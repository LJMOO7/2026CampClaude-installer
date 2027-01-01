# Run directly for command-line use, or double-click Install.cmd.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$env:PYTHONUTF8 = '1'
$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + $env:Path
}
function Require-Winget {
    if (!(Get-Command winget -ErrorAction SilentlyContinue)) {
        throw 'Install Git for Windows and Python 3.9+ manually, or install Microsoft App Installer (winget), then rerun.'
    }
}
function Find-Python {
    foreach ($candidate in @('py', 'python3', 'python')) {
        $command = Get-Command $candidate -ErrorAction SilentlyContinue
        if (!$command -or ($command.Source -like '*WindowsApps*' -and $candidate -ne 'py')) { continue }
        $prefix = @()
        if ($candidate -eq 'py') { $prefix = @('-3') }
        $previousPreference = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            & $command.Source @prefix -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)' 2>$null
            $probeExit = $LASTEXITCODE
        } finally { $ErrorActionPreference = $previousPreference }
        if ($probeExit -eq 0) { return @{ Exe=$command.Source; Prefix=$prefix } }
    }
    $known = Join-Path $env:LOCALAPPDATA 'Programs/Python/Python313/python.exe'
    if (Test-Path -LiteralPath $known) { return @{ Exe=$known; Prefix=@() } }
    return $null
}
try {
    if ($args -contains '--uninstall') {
        # Uninstalling must not install Git, Python or anything else first.
        $python = Find-Python
        if (!$python) { throw 'Python 3.9+ is needed to uninstall.' }
        $prefix = $python.Prefix
        $rest = @($args | Where-Object { $_ -ne '--uninstall' })
        & $python.Exe @prefix (Join-Path $PSScriptRoot 'uninstaller.py') @rest
        exit $LASTEXITCODE
    }
    if (!(Get-Command git -ErrorAction SilentlyContinue)) {
        Require-Winget
        & winget install --exact --id Git.Git --source winget --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE) { throw 'Git installation failed. Install Git for Windows and rerun.' }
        Refresh-Path
        if (!(Get-Command git -ErrorAction SilentlyContinue)) { throw 'Git installed. Open a new terminal or sign in again, then rerun.' }
    }
    $python = Find-Python
    if (!$python) {
        Require-Winget
        & winget install --exact --id Python.Python.3.13 --source winget --scope user --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE) { throw 'Python installation failed. Install Python 3.9+ and rerun.' }
        Refresh-Path
        $python = Find-Python
        if (!$python) { throw 'Python installed. Open a new terminal, then rerun.' }
    }
    if (($args -notcontains '--sync-only') -and ($args -notcontains '--help') -and
        !(Test-Path -LiteralPath (Join-Path $env:WINDIR 'System32/vcruntime140_1.dll'))) {
        Require-Winget
        Write-Host 'Installing the Microsoft Visual C++ runtime used by native simulator/bridge libraries...'
        & winget install --exact --id 'Microsoft.VCRedist.2015+.x64' --source winget --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE) { throw 'Visual C++ runtime installation failed. Install the current Microsoft x64 Visual C++ Redistributable, then rerun.' }
    }
    $prefix = $python.Prefix
    & $python.Exe @prefix (Join-Path $PSScriptRoot 'installer.py') @args
    exit $LASTEXITCODE
} catch {
    Write-Host "INSTALLATION STOPPED: $_" -ForegroundColor Red
    exit 1
}

# Install acm on native Windows. Running it again overwrites the install with this source.
#   .\install.ps1              Copy the CLI to ~\.local\bin with acm.cmd beside it, wrap the statusline, then run acm setup
#   .\install.ps1 -Uninstall   Revert the profile lines and the statusline that setup added, and remove the CLI
#                              (account folders and ~\.acm are kept)
#
# Windows PowerShell may refuse to run a downloaded script. Then run it as
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#
# acm setup asks about the PowerShell profile and the accounts, one at a time. Outside a terminal it only shows the steps left.
# To skip the questions and take the defaults: $env:ACM_SETUP = "--yes"; .\install.ps1
#
# What native Windows lacks next to macOS and Linux is listed in docs/platforms.md.
param([switch]$Uninstall)
$ErrorActionPreference = "Stop"
$Dir = $PSScriptRoot
$UserHome = $env:USERPROFILE
$Bin = Join-Path $UserHome ".local\bin"
$Acm = Join-Path $Bin "acm"
$Cmd = Join-Path $Bin "acm.cmd"

function Find-Python {
    # The py launcher comes with the python.org installer. A bare python may be the Microsoft Store stub, which prints nothing
    $check = "import sys; assert sys.version_info >= (3, 9); print(sys.executable)"
    foreach ($c in @(@("py", "-3"), @("python"), @("python3"))) {
        if (-not (Get-Command $c[0] -CommandType Application -ErrorAction SilentlyContinue)) { continue }
        $rest = @($c | Select-Object -Skip 1)
        try { $out = & $c[0] @rest -c $check 2>$null } catch { continue }
        if ($LASTEXITCODE -eq 0 -and $out) { return ($out | Select-Object -Last 1).Trim() }
    }
    return $null
}

if ($Uninstall) {
    if (Test-Path $Cmd) {
        & $Cmd setup --undo
        & $Cmd uninstall-statusline
    }
    Remove-Item -Force -ErrorAction SilentlyContinue $Acm, $Cmd
    Write-Output "Removed. Account folders (~\.claude-<id>) and the state folder (~\.acm) were kept."
    exit 0
}

$Python = Find-Python
if (-not $Python) {
    Write-Error "Missing Python 3.9 or newer. Install it from https://www.python.org/downloads/windows/ and run this again"
    exit 1
}
if (-not (Get-Command claude -CommandType Application -ErrorAction SilentlyContinue) -and
    -not (Test-Path (Join-Path $Bin "claude.exe"))) {
    Write-Error "Missing claude. Install Claude Code first: irm https://claude.ai/install.ps1 | iex"
    exit 1
}

New-Item -ItemType Directory -Force $Bin | Out-Null
Copy-Item -Force (Join-Path $Dir "bin\acm") $Acm
# cmd.exe reads a .cmd file in the console code page, so write it in that code page for a path with Korean or other letters
$oem = [Text.Encoding]::GetEncoding([Globalization.CultureInfo]::CurrentCulture.TextInfo.OEMCodePage)
$shim = "@echo off`r`n`"$Python`" -X utf8 `"%~dp0acm`" %*`r`n"
# acm upgrade runs this script from inside acm.cmd. cmd.exe reads a running .cmd file again after each command, so the file is
# rewritten only when it changes, as when Python moved
$same = (Test-Path $Cmd) -and ([IO.File]::ReadAllText($Cmd, $oem) -ceq $shim)
if (-not $same) { [IO.File]::WriteAllText($Cmd, $shim, $oem) }
Write-Output "CLI: $Cmd"

$State = if ($env:ACM_HOME) { $env:ACM_HOME } else { Join-Path $UserHome ".acm" }
New-Item -ItemType Directory -Force $State | Out-Null
$commit = ""
$dirty = $false
# Windows PowerShell turns a native command's error output into an error, which stops this script, so git runs inside try
try {
    $commit = (git -C $Dir rev-parse --short HEAD 2>$null)
    if ($commit -and (git -C $Dir status --porcelain 2>$null)) { $dirty = $true }
} catch {
    $commit = ""
}
$install = [ordered]@{ source = $Dir; commit = "$commit"; dirty = $dirty; no_app = $true;
                       installed_at = (Get-Date -Format "yyyy-MM-dd HH:mm") }
# Without a BOM, so Python reads it as plain UTF-8
[IO.File]::WriteAllText((Join-Path $State "install.json"), ($install | ConvertTo-Json), (New-Object Text.UTF8Encoding $false))

$onPath = ($env:Path -split ";") | Where-Object { $_.TrimEnd("\") -ieq $Bin }
if (-not $onPath) {
    Write-Output "Note: $Bin is not on PATH in this window. acm setup adds it to the PowerShell profile"
}

& $Cmd install-statusline
Write-Output ""
if ($env:ACM_SETUP) { & $Cmd setup $env:ACM_SETUP } else { & $Cmd setup }
Write-Output ""
& $Cmd status

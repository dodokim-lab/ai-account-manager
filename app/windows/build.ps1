# Build the ACM tray app for Windows.
#   .\build.ps1                    Build build\ACM.exe next to this script
#   .\build.ps1 -OutDir <folder>   Build ACM.exe into that folder
#
# It needs only the C# compiler that comes with .NET Framework 4, which Windows 10 and 11 have, and it installs nothing.
# install.ps1 picks the folder, quits the running app before the build, and starts the new one after it.
param([string]$OutDir)
$ErrorActionPreference = "Stop"
$Dir = $PSScriptRoot
if (-not $OutDir) { $OutDir = Join-Path $Dir "build" }

$Framework = $null
foreach ($bits in "Framework64", "Framework") {
    $cand = Join-Path $env:WINDIR "Microsoft.NET\$bits\v4.0.30319"
    if (Test-Path (Join-Path $cand "csc.exe")) { $Framework = $cand; break }
}
if (-not $Framework) {
    Write-Error "Missing csc.exe, the C# compiler of .NET Framework 4, under $env:WINDIR\Microsoft.NET"
    exit 1
}

New-Item -ItemType Directory -Force $OutDir | Out-Null
$Exe = Join-Path $OutDir "ACM.exe"
$Plain = Join-Path $OutDir "ACM-plain.exe"
$Icon = Join-Path $OutDir "ACM.ico"
$Sources = @(Get-ChildItem (Join-Path $Dir "Sources") -Filter *.cs | ForEach-Object { $_.FullName })
$Options = @("/nologo", "/target:winexe", "/optimize+", "/lib:$Framework\WPF",
             "/r:PresentationFramework.dll", "/r:PresentationCore.dll", "/r:WindowsBase.dll", "/r:System.Xaml.dll",
             "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll", "/r:System.Web.Extensions.dll")

function Invoke-Compiler([string[]]$more) {
    & (Join-Path $Framework "csc.exe") @Options @more @Sources
    if ($LASTEXITCODE) {
        Write-Error "csc.exe could not build the tray app"
        exit 1
    }
}

# The logo is drawn in code, so no icon file is kept in the repo. The first build has no icon and writes one,
# and the second build puts it into ACM.exe
Invoke-Compiler @("/out:$Plain")
$run = Start-Process -FilePath $Plain -ArgumentList "--write-icon `"$Icon`"" -Wait -PassThru -WindowStyle Hidden
if ($run.ExitCode -or -not (Test-Path $Icon)) {
    Write-Error "$Plain could not write the icon"
    exit 1
}
Invoke-Compiler @("/out:$Exe", "/win32icon:$Icon")
Remove-Item -Force $Plain, $Icon
Write-Output "Built: $Exe"

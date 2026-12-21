# Native Windows build: no Mac, Mono or Visual Studio installation is required.
param(
    [Parameter(Mandatory=$true)][string]$SourceRoot,
    [Parameter(Mandatory=$true)][string]$Destination,
    [Parameter(Mandatory=$true)][string]$Cache
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$release = Get-ItemPropertyValue 'HKLM:\SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full' -Name Release -ErrorAction SilentlyContinue
if (!$release -or $release -lt 528040) { throw 'Install Microsoft .NET Framework 4.8, then run this installer again.' }
$SourceRoot = (Resolve-Path -LiteralPath $SourceRoot).Path
New-Item -ItemType Directory -Force -Path $Cache | Out-Null
$metadata = Get-Content -LiteralPath (Join-Path $SourceRoot 'windows/build.sh') -Raw
function Source-Value([string]$Name) {
    $match = [regex]::Match($metadata, '(?m)^' + [regex]::Escape($Name) + '="([^"\r\n]+)"')
    if (!$match.Success) { throw "The bridge packaging metadata no longer provides $Name. Update the installer." }
    return $match.Groups[1].Value
}
function Download-Checked([string]$Url, [string]$Path, [string]$Hash) {
    if ((Test-Path -LiteralPath $Path) -and (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -eq $Hash) { return }
    $partial = $Path + '.part'
    try {
        Write-Host "Downloading $(Split-Path $Path -Leaf)..."
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $partial -TimeoutSec 60
        if ((Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash -ne $Hash) { throw "Checksum mismatch: $Path" }
        Move-Item -LiteralPath $partial -Destination $Path -Force
    } finally { if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial -Force } }
}
function Package([string]$Name, [string]$Version, [string]$Hash) {
    $zip = Join-Path $Cache "$Name-$Version.zip"
    Download-Checked "https://api.nuget.org/v3-flatcontainer/$Name/$Version/$Name.$Version.nupkg" $zip $Hash
    $dir = Join-Path $Cache "$Name-$Version"
    Expand-Archive -LiteralPath $zip -DestinationPath $dir -Force
    return $dir
}
function Download-Unpacked([string]$Url, [string]$Name, [string]$Dll, [string]$Hash) {
    $dir = Join-Path $Cache $Name
    $zip = Join-Path $Cache ($Name + '.zip')
    if (!(Test-Path -LiteralPath (Join-Path $dir $Dll)) -or
        (Get-FileHash -LiteralPath (Join-Path $dir $Dll) -Algorithm SHA256).Hash -ne $Hash) {
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $zip -TimeoutSec 60
        Expand-Archive -LiteralPath $zip -DestinationPath $dir -Force
    }
    if ((Get-FileHash -LiteralPath (Join-Path $dir $Dll) -Algorithm SHA256).Hash -ne $Hash) { throw "Checksum mismatch: $Dll" }
    return $dir
}
$roslyn = Package 'microsoft.net.compilers.toolset' '4.8.0' '37333f4f1e2ce55e621355d6da651dc23d4cb5f94a8f76b9478816e87f110ad9'
$framework = Package 'microsoft.netframework.referenceassemblies.net48' (Source-Value 'REF_VERSION') (Source-Value 'REF_SHA256')
$vigemVersion = Source-Value 'VIGEM_VERSION'
$vigem = Download-Unpacked "https://api.nuget.org/v3-flatcontainer/nefarius.vigem.client/$vigemVersion/nefarius.vigem.client.$vigemVersion.nupkg" "vigem-$vigemVersion" 'lib/net452/Nefarius.ViGEm.Client.dll' (Source-Value 'VIGEM_SHA256')
$sdlVersion = Source-Value 'SDL_VERSION'
$sdl = Download-Unpacked "https://github.com/libsdl-org/SDL/releases/download/release-$sdlVersion/SDL2-$sdlVersion-win32-x64.zip" "sdl-$sdlVersion" 'SDL2.dll' (Source-Value 'SDL_SHA256')
$build = Join-Path $SourceRoot 'windows/build/native-windows'
New-Item -ItemType Directory -Force -Path $build | Out-Null
$csc = Join-Path $roslyn 'tasks/net472/csc.exe'
$references = Join-Path $framework 'build/.NETFramework/v4.8'
$common = @('-nologo', '-noconfig', '-nostdlib', '-langversion:7.3', '-optimize+', '-platform:x64')
foreach ($assembly in @('mscorlib', 'System', 'System.Core', 'System.Drawing', 'System.Windows.Forms', 'System.Web.Extensions', 'System.Net.Http')) {
    $common += '-r:' + (Join-Path $references ($assembly + '.dll'))
}
$vigemDll = Join-Path $vigem 'lib/net452/Nefarius.ViGEm.Client.dll'
$common += '-r:' + $vigemDll
$sources = @(Get-ChildItem -LiteralPath (Join-Path $SourceRoot 'windows/src') -Filter '*.cs' | ForEach-Object { $_.FullName })
Copy-Item -LiteralPath $vigemDll -Destination $build -Force
$iconTool = Join-Path $build 'MakeIcon.exe'
$icon = Join-Path $build 'AppIcon.ico'
& $csc @common '-target:exe' ('-out:' + $iconTool) '-main:MakeIconMain' (Join-Path $SourceRoot 'windows/tools/MakeIconMain.cs') @sources
if ($LASTEXITCODE) { throw 'Compiling the icon tool failed.' }
& $iconTool $icon
if ($LASTEXITCODE) { throw 'Drawing the Windows icon failed.' }
$exe = Join-Path $build 'SimControllerBridge.exe'
& $csc @common '-target:winexe' ('-out:' + $exe) ('-win32icon:' + $icon) ('-win32manifest:' + (Join-Path $SourceRoot 'windows/src/app.manifest')) @sources
if ($LASTEXITCODE) { throw 'Compiling the controller bridge failed.' }
$parent = Split-Path -Path $Destination -Parent
New-Item -ItemType Directory -Force -Path $parent | Out-Null
$stage = Join-Path $parent ('.SimControllerBridge-new-' + [guid]::NewGuid())
$backup = Join-Path $parent ('.SimControllerBridge-old-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    foreach ($file in @($exe, $vigemDll, (Join-Path $sdl 'SDL2.dll'))) { Copy-Item -LiteralPath $file -Destination $stage }
    Copy-Item -LiteralPath (Join-Path $sdl 'README-SDL.txt') -Destination $stage
    foreach ($package in @($vigem, $roslyn)) {
        Get-ChildItem -LiteralPath $package -Filter 'LICENSE*' -File | ForEach-Object {
            Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $stage ((Split-Path $package -Leaf) + '-' + $_.Name))
        }
    }
    # Close only a running copy of the app being replaced, never other applications.
    Get-Process -Name SimControllerBridge -ErrorAction SilentlyContinue | Where-Object {
        $_.Path -eq (Join-Path $Destination 'SimControllerBridge.exe')
    } | ForEach-Object {
        Write-Host 'Closing the installed controller bridge before updating it...'
        Stop-Process -Id $_.Id -ErrorAction Stop
        if (!$_.WaitForExit(5000)) { throw 'Quit the bridge and rerun; it could not be replaced.' }
    }
    if (Test-Path -LiteralPath $Destination) { Move-Item -LiteralPath $Destination -Destination $backup }
    try { Move-Item -LiteralPath $stage -Destination $Destination }
    catch {
        if (Test-Path -LiteralPath $backup) { Move-Item -LiteralPath $backup -Destination $Destination }
        throw
    }
    if (Test-Path -LiteralPath $backup) { Remove-Item -LiteralPath $backup -Recurse -Force }
    Write-Host "Installed Windows bridge in $Destination"
    Write-Host 'The optional ViGEmBus driver is only needed for the real Driver Station; it is not installed automatically.'
} finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
}

<#
Windows build for the Berlin DayZ terrain (native DayZ Tools, no Proton).

  build-windows.ps1 -Stage <compiler stage> -Release <@BerlinFull out> -Terrain <terrain folder>
                    -CityOdol <city ODOL tree> -Key <.biprivatekey> [-SkipWorld] [-SkipCity]

Stage layout is the same as on Linux (project\riffy\berlinfull\berlinfull.wrp, project\riffy-world-classes,
Binarize\binarize.exe + bin\). Steps:
  1. map P: to <Stage>\project and binarize the world (1WZD -> OPRW) into <Stage>\output
  2. pack + sign the terrain archive (world, config, data, models incl. bridge/landmark models)
  3. pack + sign one archive per city tile from <CityOdol>\<tile>\*.p3d (+ config.bin from the previous archive)
  4. check every signature with DSCheckSignatures
The resulting <Release> folder is copied to the Linux server unchanged (PBOs are platform independent).
#>
param(
    [Parameter(Mandatory)] [string]$Stage,
    [Parameter(Mandatory)] [string]$Release,
    [Parameter(Mandatory)] [string]$Terrain,
    [string]$CityOdol,
    [Parameter(Mandatory)] [string]$Key,
    [switch]$SkipWorld,
    [switch]$SkipCity
)
$ErrorActionPreference = 'Stop'
$tools = 'C:\Program Files (x86)\Steam\steamapps\common\DayZ Tools\Bin'
$addonBuilder = "$tools\AddonBuilder\AddonBuilder.exe"
$signFile = "$tools\DsUtils\DSSignFile.exe"
$checkSig = "$tools\DsUtils\DSCheckSignatures.exe"
$keyName = [IO.Path]::GetFileNameWithoutExtension($Key)

function Step($text) { Write-Host "[$(Get-Date -Format HH:mm:ss)] $text" }

function Pack-Signed([string]$Source, [string]$Prefix, [string]$PboPath) {
    $tmp = Join-Path $env:TEMP ("riffy-pack-" + [guid]::NewGuid())
    New-Item -ItemType Directory $tmp | Out-Null
    & $addonBuilder $Source $tmp -clear -packonly "-prefix=$Prefix" | Out-Null
    $built = Get-ChildItem $tmp -Filter *.pbo | Select-Object -First 1
    if (-not $built) { throw "AddonBuilder produced no PBO for $Source" }
    Remove-Item "$PboPath", "$PboPath.*.bisign" -ErrorAction SilentlyContinue
    Move-Item $built.FullName $PboPath
    & $signFile $Key $PboPath | Out-Null
    if (-not (Test-Path "$PboPath.$keyName.bisign")) { throw "DSSignFile did not sign $PboPath" }
    Remove-Item $tmp -Recurse -Force
}

if (-not $SkipWorld) {
    Step 'binarize world'
    $out = Join-Path $Stage 'output'
    if (Test-Path $out) { Remove-Item $out -Recurse -Force }
    New-Item -ItemType Directory $out | Out-Null
    subst P: /d 2>$null | Out-Null
    subst P: (Join-Path $Stage 'project')
    try {
        # binarize finds binarize\bin\config.cpp relative to its process working directory; Push-Location
        # only changes PowerShell's location, so set the process directory explicitly.
        $prevCwd = [Environment]::CurrentDirectory
        [Environment]::CurrentDirectory = 'P:\'
        & (Join-Path $Stage 'Binarize\binarize.exe') -silent -norecurse -always -maxProcesses=0 `
            -addon=riffy-world-classes 'P:\riffy\berlinfull' $out berlinfull.wrp
        [Environment]::CurrentDirectory = $prevCwd
    } finally { subst P: /d | Out-Null }
    $magic = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes("$out\berlinfull.wrp")[0..3])
    if ($magic -ne 'OPRW') { throw "Binarize did not produce an OPRW world" }
    Copy-Item "$out\berlinfull.wrp" (Join-Path $Terrain 'berlinfull.wrp') -Force
}

Step 'pack + sign terrain archive'
New-Item -ItemType Directory -Force "$Release\addons" | Out-Null
Pack-Signed $Terrain 'riffy\berlinfull' "$Release\addons\berlinfull.pbo"

if ($CityOdol -and -not $SkipCity) {
    Step 'pack + sign city archives'
    foreach ($tile in Get-ChildItem $CityOdol -Directory) {
        $pbo = "$Release\addons\berlin_city_$($tile.Name).pbo"
        $src = Join-Path $env:TEMP ("riffy-city-" + $tile.Name)
        if (Test-Path $src) { Remove-Item $src -Recurse -Force }
        New-Item -ItemType Directory $src | Out-Null
        Copy-Item "$($tile.FullName)\*.p3d" $src
        $cfg = Join-Path $tile.FullName 'config.bin'
        if (Test-Path $cfg) { Copy-Item $cfg $src }
        Pack-Signed $src "riffy\berlinfull\models\city\$($tile.Name)" $pbo
        Remove-Item $src -Recurse -Force
    }
}

Step 'check signatures'
& $checkSig -deep "$Release\addons" "$Release\keys"
if (Get-ChildItem $Release -Recurse -Filter *.biprivatekey) { throw 'private key inside the release folder' }
Step "release ready: $Release"

<#
Put finished landmark runs into the DayZ build on the Windows PC and rebuild the terrain archive.

  integrate-landmarks.ps1 -Native <...\work\berlin-native> -Runs <run dir>[,<run dir>...] -BaseRelease <@BerlinFull>
                          -Out <new release folder> -Key <.biprivatekey> [-WrpIn <editable 1WZD wrp>]

1. binarize each landmark MLOD (native binarize.exe, P: = scratch drive) -> ODOL
2. place_landmarks.py: remove what stands on each footprint, flatten, place the landmark  -> editable WRP
3. copy ODOL + PAA into the compiler stage and the terrain folder (models\landmarks\<name>\)
4. build-windows.ps1 -SkipCity on a copy of the base release (city archives are reused unchanged)
#>
param(
    [Parameter(Mandatory)] [string]$Native,
    [Parameter(Mandatory)] [string[]]$Runs,
    [Parameter(Mandatory)] [string]$BaseRelease,
    [Parameter(Mandatory)] [string]$Out,
    [Parameter(Mandatory)] [string]$Key,
    [string]$WrpIn = "$Native\footprint-fit\city-v3\berlinfull.wrp",
    [string]$Python = 'C:\Users\test\dayz-venv\Scripts\python.exe'
)
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$fit = "$Native\MAP\tools\dayz_terrain\footprint_fit"
$stage = "$Native\footprint-fit\build-final\stage"
$terrain = "$Native\footprint-fit\build-final\terrain"
$scratch = Join-Path $env:TEMP 'riffy-landmark-pdrive'
function Step($t) { Write-Host "[$(Get-Date -Format HH:mm:ss)] $t" }

Step 'binarize landmark models'
if (Test-Path $scratch) { Remove-Item $scratch -Recurse -Force }
foreach ($run in $Runs) {
    $name = Split-Path $run -Leaf
    $src = "$scratch\riffy\berlinfull\models\landmarks\$name"
    New-Item -ItemType Directory -Force $src | Out-Null
    Copy-Item "$run\out\$name.p3d", "$run\out\${name}_co.paa" $src
    & "$here\bin-models.ps1" -PDrive $scratch -Folder "riffy\berlinfull\models\landmarks\$name" -Out "$scratch-out\$name"
    $odol = "$scratch-out\$name\$name.p3d"
    if (-not (Test-Path $odol)) { throw "binarize failed for $name" }
    foreach ($dest in "$stage\project\riffy\berlinfull\models\landmarks\$name", "$terrain\models\landmarks\$name") {
        New-Item -ItemType Directory -Force $dest | Out-Null
        Copy-Item $odol, "$run\out\${name}_co.paa" $dest -Force
    }
}

Step 'place landmarks in the world'
$wrp = "$stage\project\riffy\berlinfull\berlinfull.wrp"
& $Python "$fit\place_landmarks.py" $WrpIn $wrp @Runs
if ($LASTEXITCODE -ne 0) { throw 'place_landmarks.py failed' }

Step 'release copy'
if (Test-Path $Out) { Remove-Item $Out -Recurse -Force }
Copy-Item $BaseRelease $Out -Recurse
& "$fit\build-windows.ps1" -Stage $stage -Release $Out -Terrain $terrain -Key $Key -SkipCity

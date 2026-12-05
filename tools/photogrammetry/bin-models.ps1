# Binarize MLOD models (MLOD -> ODOL) with the native DayZ Tools binarize.exe.
# bin-models.ps1 -PDrive <folder mapped as P:> -Folder <folder below P:, e.g. riffy\berlinfull\models\universal> -Out <dir>
param([string]$PDrive, [string]$Folder, [string]$Out)
$ErrorActionPreference = 'Continue'
$bin = 'C:\Program Files (x86)\Steam\steamapps\common\DayZ Tools\Bin\Binarize\binarize.exe'
subst P: /d 2>$null | Out-Null
subst P: $PDrive
New-Item -ItemType Directory -Force $Out | Out-Null
Push-Location P:\
& $bin -targetBonesInterval=56 -maxProcesses=0 -always -silent -norecurse "P:\$Folder" $Out 2>&1 | Select-Object -Last 15
Pop-Location
subst P: /d | Out-Null
Get-ChildItem $Out -Recurse -Filter *.p3d | ForEach-Object {
  $m = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($_.FullName)[0..3]); "$($_.Name) $m $($_.Length)" }

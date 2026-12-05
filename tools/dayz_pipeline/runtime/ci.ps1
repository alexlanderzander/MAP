[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$AssetDir,
    [Parameter(Mandatory)][string]$Pbo,
    [Parameter(Mandatory)][string]$Out
)
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path $PSScriptRoot -Parent) 'private_bundle.ps1')
$harness = Join-Path $PSScriptRoot 'accept.py'
$root = Join-Path ([IO.Path]::GetTempPath()) ('dayz-engine-' + [guid]::NewGuid().ToString('N'))
try {
    $server = $env:DAYZ_SERVER_EXE
    $terrain = $env:DAYZ_TERRAIN_MOD
    $missing = @()
    if (-not (Test-Path -LiteralPath $Pbo -PathType Leaf)) { $missing += 'compiled ODOL PBO missing' }
    if ((-not $server -or -not $terrain) -and -not $env:DAYZ_ENGINE_BUNDLE_URL -and -not $env:DAYZ_ENGINE_BUNDLE_SHA256) {
        $missing += 'DayZ server and berlinfull terrain bundle not provisioned'
    }
    if ($missing.Count) {
        python $harness --asset-dir $AssetDir --out $Out --prepare-only --unavailable-reason ($missing -join ', ')
        if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the acceptance mission' }
        return
    }
    if (-not $server -or -not $terrain) {
        [void](Restore-PrivateBundle $env:DAYZ_ENGINE_BUNDLE_URL $env:DAYZ_ENGINE_BUNDLE_SHA256 $root)
        $server = Join-Path $root 'server/DayZServer_x64.exe'
        $terrain = Join-Path $root '@BerlinFull'
    }
    python $harness --asset-dir $AssetDir --out $Out --pbo $Pbo --server $server --terrain-mod $terrain
    if ($LASTEXITCODE -ne 0) { throw 'DayZ engine acceptance failed. See engine-result.json.' }
} catch {
    if (-not (Test-Path (Join-Path $Out 'engine-result.json')) -and -not (Test-Path $Out)) {
        python $harness --asset-dir $AssetDir --out $Out --prepare-only --unavailable-reason 'Runner failed to provision the requested engine bundle'
    }
    throw
} finally {
    if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force }
}

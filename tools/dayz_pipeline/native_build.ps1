# Compile the single runner MLOD using Bohemia's DayZ Binarize on a Windows worker.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Addon,
    [Parameter(Mandatory)][string]$Out,
    [string]$Tools = $env:DAYZ_TOOLS_ROOT,
    [string]$GameProject = $env:DAYZ_PROJECT_ROOT,
    [switch]$TrySteam,
    [switch]$RequireNative
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. "$PSScriptRoot/private_bundle.ps1"

function Invoke-Bounded([string]$Exe, [string[]]$Arguments, [string]$Cwd, [int]$Seconds, [string]$Log) {
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $Exe
    $info.WorkingDirectory = $Cwd
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    foreach ($arg in $Arguments) { $info.ArgumentList.Add($arg) }
    $process = [Diagnostics.Process]::new()
    $process.StartInfo = $info
    try {
        if (-not $process.Start()) { throw "Could not launch $Exe" }
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        $finished = $process.WaitForExit($Seconds * 1000)
        if (-not $finished) { $process.Kill($true); $process.WaitForExit() }
        # The Steam bootstrapper may relaunch itself with inherited pipes.
        $logText = foreach ($stream in @($stdout, $stderr)) {
            if ($stream.Wait(5000)) { $stream.Result }
        }
        $logText | Set-Content -LiteralPath $Log -Encoding utf8
        if (-not $finished) { throw "Timed out after $Seconds seconds running $([IO.Path]::GetFileName($Exe))" }
        return $process.ExitCode
    } finally { $process.Dispose() }
}
function Write-Receipt {
    $receipt | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $Out 'native-build.json') -Encoding utf8
}
function Get-Tool([string]$Root) {
    if ($Root) {
        $candidate = Join-Path $Root 'Bin/Binarize/binarize.exe'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return (Resolve-Path $candidate).Path }
    }
    return $null
}

# Private, pre-provisioned official tool bundle. Keep its signed URL out of diagnostics.
function Restore-PrivateTools([string]$Staging) {
    $unpacked = Join-Path $Staging 'private-tools'
    if (-not (Restore-PrivateBundle $env:DAYZ_TOOLS_BUNDLE_URL $env:DAYZ_TOOLS_BUNDLE_SHA256 $unpacked)) {
        return $null
    }
    $expected = @(Get-ChildItem -LiteralPath $unpacked -Recurse -File -Filter 'binarize.exe' |
        Where-Object { $_.FullName.Replace('/', '\').EndsWith('\Bin\Binarize\binarize.exe', [StringComparison]::OrdinalIgnoreCase) })
    if ($expected.Count -ne 1) { throw 'Private tools archive must contain exactly one Bin/Binarize/binarize.exe' }
    return $expected[0].FullName
}

$Addon = (Resolve-Path -LiteralPath $Addon).Path
$Out = [IO.Path]::GetFullPath($Out)
if ($Out.StartsWith($Addon + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase) -or $Out -eq $Addon) {
    throw 'Choose a separate native output directory'
}
if (Test-Path -LiteralPath $Out) {
    if (@(Get-ChildItem -LiteralPath $Out -Force).Count) { throw "Native output directory must be empty: $Out" }
} else { [void](New-Item -ItemType Directory -Path $Out) }
$receipt = [ordered]@{status='starting'; engine_tested=$false; steam_app=830640; source_p3d_sha256=$null}
$temp = Join-Path ([IO.Path]::GetTempPath()) ('berlin-native-' + [Guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $temp)
$drive = $null
try {
    $models = @(Get-ChildItem -LiteralPath $Addon -Recurse -Filter '*.p3d' -File)
    if ($models.Count -ne 1) { throw 'Expected exactly one source P3D under door/addon' }
    $model = $models[0]
    $prefix = (Get-Content -LiteralPath (Join-Path $Addon '$PBOPREFIX$') -Raw).Trim().Replace('/','\')
    if ($prefix -ne 'riffy\berlinfull\models\city') { throw "Unexpected building prefix: $prefix" }
    $relative = [IO.Path]::GetRelativePath($Addon,$model.FullName).Replace('/','\')
    if ($relative -notmatch '^lod2_[0-9]{3}_[0-9]{4}\\berlin_[a-z0-9_]+\.p3d$') { throw "Unexpected building path: $relative" }
    if ([Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($model.FullName),0,4) -ne 'MLOD') { throw 'Expected an editable MLOD input' }
    if (-not (Test-Path -LiteralPath (Join-Path $model.DirectoryName 'model.cfg'))) { throw 'Missing door animation configuration' }
    $receipt.source_p3d_sha256 = (Get-FileHash -LiteralPath $model.FullName).Hash.ToLowerInvariant()
    $receipt.asset = "$prefix\$relative"

    $exe = Get-Tool $Tools
    if (-not $exe -and ${env:ProgramFiles(x86)}) {
        $exe = Get-Tool (Join-Path ${env:ProgramFiles(x86)} 'Steam/steamapps/common/DayZ Tools')
    }
    if ($exe) {
        $receipt.tools_source = 'installed'
    } else {
        $exe = Restore-PrivateTools $temp
        if ($exe) {
            $receipt.tools_source = 'private-provisioned-official'
            $receipt.private_bundle_sha256_verified = $true
        }
    }
    $reason = 'Official DayZ Tools Bin/Binarize/binarize.exe not installed on this runner'
    if (-not $exe -and $TrySteam) {
        try {
            $steamRoot = Join-Path $temp 'steam'
            $install = Join-Path $temp 'dayztools'
            [void](New-Item -ItemType Directory -Path $steamRoot)
            $zip = Join-Path $temp 'steamcmd.zip'
            $url = 'https://steamcdn-a.akamaihd.net/client/installer/steamcmd.zip'
            $receipt.steamcmd_url = $url
            Invoke-WebRequest -Uri $url -OutFile $zip -TimeoutSec 60
            Expand-Archive -LiteralPath $zip -DestinationPath $steamRoot
            $steamLog = Join-Path $Out 'steamcmd.log'
            $cmd = Join-Path $steamRoot 'steamcmd.exe'
            $argsForSteam = @('+@ShutdownOnFailedCommand','1','+@NoPromptForPassword','1',
                              '+force_install_dir',$install,'+login','anonymous','+app_update','830640','validate','+quit')
            foreach ($attempt in 1..2) {
                $rc = Invoke-Bounded $cmd $argsForSteam $steamRoot 240 $steamLog
                $exe = Get-Tool $install
                if ($exe) { $receipt.tools_source = "steam-app-830640"; break }
                $tail = (Get-Content -LiteralPath $steamLog -Tail 12) -join ' '
                $reason = "SteamCMD exit $rc, official DayZ Tools unavailable: $tail"
                if ($tail -match 'No subscription|No license|Access Denied|Invalid Platform|Failed to install app') { break }
            }
        } catch { $reason = $_.Exception.Message }
    }
    if (-not $exe) {
        $receipt.status = 'unavailable'
        $receipt.reason = $reason
        Write-Receipt
        if ($RequireNative) { throw $reason }
        Write-Warning $reason
        return
    }

    $receipt.compiler_sha256 = (Get-FileHash -LiteralPath $exe).Hash.ToLowerInvariant()
    $receipt.compiler_version = (Get-Item -LiteralPath $exe).VersionInfo.FileVersion
    $project = Join-Path $temp 'project'
    $source = Join-Path $project $prefix
    [void](New-Item -ItemType Directory -Path $source -Force)
    Get-ChildItem -LiteralPath $Addon -Force | Copy-Item -Destination $source -Recurse
    $roadway = 'DZ\surfaces\data\roadway\concrete_ext.paa'
    if (-not $GameProject -and (Test-Path 'P:\DZ')) { $GameProject = 'P:\' }
    $receipt.stock_roadway_input = $false
    if ($GameProject -and (Test-Path -LiteralPath (Join-Path $GameProject $roadway))) {
        $stock = Join-Path $project $roadway
        [void](New-Item -ItemType Directory -Path (Split-Path $stock) -Force)
        Copy-Item -LiteralPath (Join-Path $GameProject $roadway) -Destination $stock
        $receipt.stock_roadway_input = $true
    }
    $letter = @('P','Q','R','V','Y') | Where-Object { -not (Test-Path ("${_}:\")) } | Select-Object -First 1
    if (-not $letter) { throw 'No free project drive letter' }
    & subst "${letter}:" $project
    if ($LASTEXITCODE) { throw "Unable to stage project drive $letter" }
    $drive = "${letter}:"
    $dest = Join-Path $temp 'compiled'
    [void](New-Item -ItemType Directory -Path $dest)
    $inputDir = "$drive\$prefix\$([IO.Path]::GetDirectoryName($relative))"
    $compilerArgs = @('-silent','-norecurse','-always','-maxProcesses=0',$inputDir,$dest,$model.Name)
    $rc = Invoke-Bounded $exe $compilerArgs "$drive\" 180 (Join-Path $Out 'binarize.log')
    if ($rc -ne 0) { throw "DayZ Binarize exited $rc" }
    $native = Join-Path $dest $model.Name
    $bytes = [IO.File]::ReadAllBytes($native)
    if ($bytes.Length -lt 20 -or [Text.Encoding]::ASCII.GetString($bytes,0,4) -ne 'ODOL') { throw 'Compiler output is not ODOL' }
    $receipt.odol_version = [BitConverter]::ToUInt32($bytes,4)
    $text = [Text.Encoding]::ASCII.GetString($bytes)
    if ($text.IndexOf($model.BaseName+'_Skeleton',[StringComparison]::OrdinalIgnoreCase) -lt 0 -or
        $text.IndexOf('door1',[StringComparison]::OrdinalIgnoreCase) -lt 0) { throw 'Compiled model lacks expected door and skeleton names' }
    $receipt.compiled_skeleton_name_found = $true
    $receipt.odol_sha256 = (Get-FileHash -LiteralPath $native).Hash.ToLowerInvariant()
    $receipt.odol_bytes = $bytes.Length
    $finalAddon = Join-Path $Out 'addon'
    Copy-Item -LiteralPath $source -Destination $finalAddon -Recurse
    Copy-Item -LiteralPath $native -Destination (Join-Path $finalAddon $relative) -Force
    $receipt.status = 'compiled'
    Write-Receipt
} catch {
    if ($receipt.status -ne 'unavailable') {
        $receipt.status = 'failed'
        $receipt.reason = $_.Exception.Message
        Write-Receipt
    }
    throw
} finally {
    if ($drive) { & subst $drive /D | Out-Null }
    Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue
}

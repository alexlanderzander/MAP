# Restore a user-provisioned, checksum-pinned private ZIP on the ephemeral worker.
# Return false for an unconfigured pair. Never include the URL in output or exceptions.
function Restore-PrivateBundle([string]$Url, [string]$Digest, [string]$Path, [int]$TimeoutSeconds = 240) {
    if (-not $Url -and -not $Digest) { return $false }
    $uri = $null
    if (-not [Uri]::TryCreate($Url, [UriKind]::Absolute, [ref]$uri) -or $uri.Scheme -ne 'https' -or
            $Digest -notmatch '^[a-fA-F0-9]{64}$') { throw 'Private bundle requires an HTTPS URL and SHA-256 pair' }
    if (Test-Path -LiteralPath $Path) { throw 'Choose a new private bundle extraction directory' }
    $parent = Split-Path ([IO.Path]::GetFullPath($Path))
    $staging = Join-Path $parent ('bundle-' + [Guid]::NewGuid().ToString('N'))
    $archive = "$staging.zip"
    try {
        try {
            $null = Invoke-WebRequest -Uri $uri -OutFile $archive -TimeoutSec $TimeoutSeconds -Verbose:$false -Debug:$false -ProgressAction SilentlyContinue
        } catch { throw 'Private bundle HTTPS download failed (URL withheld)' }
        if ((Get-FileHash -LiteralPath $archive).Hash -ne $Digest) { throw 'Private bundle SHA-256 mismatch' }
        # ExtractToDirectory rejects archive members outside the destination.
        [IO.Compression.ZipFile]::ExtractToDirectory($archive, $staging)
        [IO.Directory]::Move($staging, $Path)
        return $true
    } finally {
        Remove-Item -LiteralPath $archive -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue
    }
}

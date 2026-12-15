[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PackageDirectory,
    [string]$OutputDirectory,
    [string]$CompilerPath,
    [string]$SignToolPath
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$packageRoot = (Resolve-Path -LiteralPath $PackageDirectory).Path
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $repoRoot 'dist' }
New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
$outputRoot = (Resolve-Path -LiteralPath $OutputDirectory).Path
if (-not $CompilerPath) { $CompilerPath = Join-Path $repoRoot 'build/installer-tools/inno/ISCC.exe' }
if (-not (Test-Path -LiteralPath $CompilerPath)) { throw 'Run scripts/setup-installer-tools.ps1 first.' }
$manifest = Get-Content -LiteralPath (Join-Path $packageRoot 'build-manifest.json') -Raw | ConvertFrom-Json
foreach ($record in $manifest.files) {
    $file = [IO.Path]::GetFullPath((Join-Path $packageRoot $record.path))
    if (-not $file.StartsWith($packageRoot + [IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)) { throw 'Payload file outside package.' }
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant() -cne $record.sha256) { throw 'Payload checksum mismatch.' }
}
$version = (Get-Content -LiteralPath (Join-Path $packageRoot 'VERSION.txt') -Raw).Trim()
if ($version -cne $manifest.version -or $version -notmatch '^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$') { throw 'Version mismatch.' }
$suffix = if ($manifest.test_only) { '-TEST-ONLY' } else { '' }
$name = "aws-connect-$version$suffix-windows-x64-Setup"
& $CompilerPath "/DPackageDir=$packageRoot" "/DAppVersion=$version" "/DOutputDir=$outputRoot" "/DOutputName=$name" (Join-Path $repoRoot 'packaging/aws_connect.iss')
if ($LASTEXITCODE -ne 0) { throw 'Installer compiler failed.' }
$setup = Join-Path $outputRoot "$name.exe"
$pinRecord = @($manifest.files | Where-Object { $_.path -ceq 'UPDATE-PUBLISHER.sha256' })
if ($pinRecord.Count -eq 1) {
    $pin = (Get-Content -LiteralPath (Join-Path $packageRoot $pinRecord[0].path) -Raw).Trim()
    if ($pin -cnotmatch '^[0-9a-f]{64}$') { throw 'Invalid Setup publisher certificate pin.' }
    $signers = @(Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert | Where-Object {
        $_.HasPrivateKey -and
        $_.GetCertHashString([Security.Cryptography.HashAlgorithmName]::SHA256).ToLowerInvariant() -ceq $pin
    })
    if ($signers.Count -ne 1) { throw 'Install the pinned code-signing certificate in Cert:\CurrentUser\My.' }
    if (-not $SignToolPath) { $SignToolPath = (Get-Command signtool.exe -ErrorAction Stop).Source }
    & $SignToolPath sign /sha1 $signers[0].Thumbprint /fd SHA256 /tr https://timestamp.digicert.com /td SHA256 $setup
    if ($LASTEXITCODE -ne 0) { throw 'Setup signing failed.' }
    $signature = Get-AuthenticodeSignature -LiteralPath $setup
    if ($signature.Status -ne 'Valid' -or $signature.SignatureType -ne 'Authenticode' -or
        $signature.SignerCertificate.GetCertHashString([Security.Cryptography.HashAlgorithmName]::SHA256).ToLowerInvariant() -cne $pin) {
        throw 'Setup Authenticode verification failed.'
    }
}
$hash = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -LiteralPath "$setup.sha256" -Encoding ascii -Value "$hash  $name.exe"
Write-Output $setup

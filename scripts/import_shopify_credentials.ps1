[Reading 64 lines from start (total: 64 lines, 0 remaining)]

# Imports the original Shopify app credentials into the local, non-OneDrive environment.
# The development_store_url field in the source note is not used as a shop domain.
$ErrorActionPreference = "Stop"

$secureDir = Join-Path $env:USERPROFILE ".nexafab-synccore"
$source = Join-Path ([Environment]::GetFolderPath("Desktop")) "Shopify_credent.txt"
if (-not (Test-Path -LiteralPath $source)) {
    $source = Join-Path $env:USERPROFILE "OneDrive\Desktop\Shopify_credent.txt"
}
$target = Join-Path $secureDir ".env"
$storeDomain = "nexafab-syncore.myshopify.com"

if (-not (Test-Path -LiteralPath $source)) {
    throw "Original Shopify credential note not found on the Desktop."
}
if (-not (Test-Path -LiteralPath $target)) {
    throw "Local environment file is missing: $target"
}
if ($storeDomain -notmatch '^[a-z0-9][a-z0-9-]*\.myshopify\.com$') {
    throw "The confirmed Shopify store domain is invalid."
}

$raw = Get-Content -Raw -LiteralPath $source
$idMatch = [regex]::Match($raw, '(?im)^\s*client\s*id\s*[:=]\s*(.*?)\s*$')
$secretMatch = [regex]::Match($raw, '(?im)^\s*client\s*secret\s*[:=]\s*(.*?)\s*$')
if (-not $idMatch.Success -or [string]::IsNullOrWhiteSpace($idMatch.Groups[1].Value)) {
    throw "Client ID is missing from the original credential note."
}
if (-not $secretMatch.Success -or [string]::IsNullOrWhiteSpace($secretMatch.Groups[1].Value)) {
    throw "Client Secret is missing from the original credential note."
}
$clientId = $idMatch.Groups[1].Value.Trim().Trim('"').Trim("'")
$clientSecret = $secretMatch.Groups[1].Value.Trim().Trim('"').Trim("'")

$updates = [ordered]@{
    "SHOPIFY_SHOP_DOMAIN" = $storeDomain
    "SHOPIFY_CLIENT_ID" = $clientId
    "SHOPIFY_CLIENT_SECRET" = $clientSecret
}
$lines = @(Get-Content -LiteralPath $target)
$seen = @{}
$newLines = foreach ($line in $lines) {
    if ($line -match '^\s*([A-Z0-9_]+)=') {
        $key = $matches[1]
        if ($updates.Contains($key)) {
            $seen[$key] = $true
            "$key=$($updates[$key])"
            continue
        }
    }
    $line
}
foreach ($key in $updates.Keys) {
    if (-not $seen.ContainsKey($key)) { $newLines += "$key=$($updates[$key])" }
}
Set-Content -LiteralPath $target -Value $newLines -Encoding utf8

Write-Output "SHOPIFY_ENV_IMPORT=success"
Write-Output "SOURCE=original_desktop_credential_note"
Write-Output "STORE_DOMAIN=nexafab-syncore.myshopify.com"
Write-Output "CLIENT_ID_IMPORTED=yes"
Write-Output "CLIENT_SECRET_IMPORTED=yes"
Write-Output "DEVELOPMENT_STORE_URL_USED=no"
Write-Output "SECRET_VALUES_DISPLAYED=no"

[executed on device: DESKTOP-4C8LBMF (268e89c4-fa17-4b03-959e-10daa79d4576)]
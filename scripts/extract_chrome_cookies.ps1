# Extract BLS cookies from Chrome's encrypted cookie store and write storage_state.json
# Requires PowerShell 7+ (uses AesGcm from .NET 5+)
# Run AFTER logging into BLS in real Chrome (Chrome can be open or closed)

param(
    [string]$StateDir = "state\shalan",
    [string]$ChromeProfile = "$env:LOCALAPPDATA\Google\Chrome\User Data\Default"
)

$outputPath = Join-Path $StateDir "storage_state.json"
$localStatePath = "$env:LOCALAPPDATA\Google\Chrome\User Data\Local State"
$cookiesDb = Join-Path $ChromeProfile "Network\Cookies"

Write-Host "Reading Chrome Local State from: $localStatePath"
Write-Host "Reading Cookies from: $cookiesDb"

# --- Step 1: Get the AES encryption key from Local State (DPAPI-protected) ---
$localState = Get-Content $localStatePath -Raw | ConvertFrom-Json
$encryptedKeyB64 = $localState.os_crypt.encrypted_key
$encryptedKeyBytes = [System.Convert]::FromBase64String($encryptedKeyB64)

# Remove the "DPAPI" prefix (first 5 bytes)
$dpApiBlob = $encryptedKeyBytes[5..($encryptedKeyBytes.Length - 1)]

# Decrypt via DPAPI
$aesKey = [System.Security.Cryptography.ProtectedData]::Unprotect(
    $dpApiBlob, $null,
    [System.Security.Cryptography.DataProtectionScope]::CurrentUser
)
Write-Host "AES key decrypted OK ($($aesKey.Length) bytes)"

# --- Step 2: Copy the Cookies SQLite file to temp (avoid lock issues) ---
$tmpCookies = [System.IO.Path]::GetTempFileName()
try {
    Copy-Item $cookiesDb $tmpCookies -Force
    Write-Host "Cookies file copied to temp"
} catch {
    Write-Host "WARNING: Could not copy Cookies file: $_"
    Write-Host "Make sure Chrome is fully closed. Trying direct open..."
    $tmpCookies = $cookiesDb
}

# --- Step 3: Query BLS cookies from SQLite ---
# Use the SQLite .NET library via reflection (not available directly)
# Instead, use a Python one-liner to dump the raw DB

$pythonScript = @"
import sqlite3, json, sys
db = sys.argv[1]
try:
    conn = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    rows = conn.execute(
        "SELECT host_key, name, value, encrypted_value, path, is_secure, is_httponly, expires_utc, samesite "
        "FROM cookies WHERE host_key LIKE '%blsinternational.com'"
    ).fetchall()
    result = []
    for r in rows:
        result.append({
            'host_key': r[0], 'name': r[1], 'value': r[2],
            'encrypted_value': list(r[3]), 'path': r[4],
            'is_secure': bool(r[5]), 'is_httponly': bool(r[6]),
            'expires_utc': r[7], 'samesite': r[8]
        })
    print(json.dumps(result))
    conn.close()
except Exception as e:
    print(json.dumps({'error': str(e)}), file=sys.stderr)
    sys.exit(1)
"@

$pythonExe = ".venv\Scripts\python.exe"
$rawRows = & $pythonExe -c $pythonScript $tmpCookies 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to read cookies DB: $rawRows"
    exit 1
}

$rows = $rawRows | ConvertFrom-Json
Write-Host "Found $($rows.Count) BLS cookies"

# --- Step 4: Decrypt each cookie value ---
Add-Type -AssemblyName System.Security

function Decrypt-ChromeCookie {
    param([byte[]]$Key, [byte[]]$EncVal)

    # Raw string value (not encrypted)
    if ($EncVal.Length -eq 0) { return $null }

    # Check v10 prefix (Chrome 80+ AES-256-GCM)
    $prefix = [System.Text.Encoding]::ASCII.GetString($EncVal[0..2])
    if ($prefix -ne "v10") {
        # Legacy DPAPI-encrypted value
        try {
            $dec = [System.Security.Cryptography.ProtectedData]::Unprotect(
                $EncVal, $null,
                [System.Security.Cryptography.DataProtectionScope]::CurrentUser
            )
            return [System.Text.Encoding]::UTF8.GetString($dec)
        } catch { return $null }
    }

    # v10: strip 3-byte prefix, then 12-byte nonce, then ciphertext (last 16 = auth tag)
    $nonce = $EncVal[3..14]
    $ciphertextWithTag = $EncVal[15..($EncVal.Length - 1)]
    $ciphertext = $ciphertextWithTag[0..($ciphertextWithTag.Length - 17)]
    $tag = $ciphertextWithTag[($ciphertextWithTag.Length - 16)..($ciphertextWithTag.Length - 1)]

    try {
        $aesGcm = [System.Security.Cryptography.AesGcm]::new([byte[]]$Key)
        $plaintext = New-Object byte[] $ciphertext.Length
        $aesGcm.Decrypt([byte[]]$nonce, [byte[]]$ciphertext, [byte[]]$tag, $plaintext, $null)
        $aesGcm.Dispose()
        return [System.Text.Encoding]::UTF8.GetString($plaintext)
    } catch {
        Write-Host "  Decrypt failed for cookie: $_"
        return $null
    }
}

$cookies = @()
foreach ($row in $rows) {
    $encBytes = [byte[]]$row.encrypted_value
    $plainVal = $row.value

    if ($encBytes.Length -gt 0) {
        $plainVal = Decrypt-ChromeCookie -Key $aesKey -EncVal $encBytes
    }

    if ($null -eq $plainVal) { continue }

    # Convert Chrome epoch (microseconds since 1601-01-01) to Unix seconds
    $expires = -1
    if ($row.expires_utc -gt 0) {
        $unixMicro = $row.expires_utc - 11644473600000000
        $expires = [math]::Floor($unixMicro / 1000000)
    }

    $sameSiteMap = @{ -1 = "Lax"; 0 = "None"; 1 = "Strict"; 2 = "Lax" }
    $sameSite = $sameSiteMap[[int]$row.samesite]
    if (-not $sameSite) { $sameSite = "Lax" }

    $cookies += @{
        name     = $row.name
        value    = $plainVal
        domain   = $row.host_key
        path     = $row.path
        secure   = $row.is_secure
        httpOnly = $row.is_httponly
        sameSite = $sameSite
        expires  = $expires
    }
    Write-Host "  Cookie: $($row.name) = $($plainVal.Substring(0, [math]::Min(30, $plainVal.Length)))..."
}

Write-Host "Decrypted $($cookies.Count) cookies"

# --- Step 5: Write Playwright storage_state.json ---
New-Item -ItemType Directory -Force -Path $StateDir | Out-Null

$storageState = @{
    cookies = $cookies
    origins = @()
}

$json = $storageState | ConvertTo-Json -Depth 10
Set-Content -Path $outputPath -Value $json -Encoding UTF8

Write-Host ""
Write-Host "SUCCESS: Session saved to $outputPath"
Write-Host "Now run: .venv\Scripts\python.exe scripts/create_appointment.py"

# Cleanup temp file
if ($tmpCookies -ne $cookiesDb) {
    Remove-Item $tmpCookies -ErrorAction SilentlyContinue
}

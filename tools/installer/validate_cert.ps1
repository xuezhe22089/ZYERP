param(
    [Parameter(Mandatory = $true)]
    [string]$Thumbprint
)

$ErrorActionPreference = 'Stop'
$normalized = ($Thumbprint -replace '[^0-9A-Fa-f]', '').ToUpperInvariant()
if ($normalized.Length -ne 40) { exit 1 }

$findType = [System.Security.Cryptography.X509Certificates.X509FindType]::FindByThumbprint
$openFlags = [System.Security.Cryptography.X509Certificates.OpenFlags]::ReadOnly
$valid = $false
$now = Get-Date

foreach ($location in @('CurrentUser', 'LocalMachine')) {
    $store = $null
    try {
        $store = New-Object System.Security.Cryptography.X509Certificates.X509Store -ArgumentList 'Root', $location
        $store.Open($openFlags)
        foreach ($certificate in $store.Certificates.Find($findType, $normalized, $false)) {
            if (($now -ge $certificate.NotBefore) -and ($now -le $certificate.NotAfter)) {
                $valid = $true
                break
            }
        }
    } catch {
    } finally {
        if ($store -ne $null) {
            try { $store.Close() } catch { }
        }
    }
    if ($valid) { break }
}

if ($valid) { exit 0 }
exit 1
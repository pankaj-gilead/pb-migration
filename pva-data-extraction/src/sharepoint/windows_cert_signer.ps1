param(
    [Parameter(Mandatory=$true)]
    [string]$ClientId,

    [Parameter(Mandatory=$true)]
    [string]$TenantId,

    [Parameter(Mandatory=$true)]
    [string]$Thumbprint,

    [string]$StorePath = "Cert:\CurrentUser\My"
)

# Signs a Microsoft Entra ID client assertion (JWT) with a certificate that is
# installed in the Windows Certificate Store. The private key never leaves the
# store; only the signed assertion is written to stdout.
# Adapted unchanged in logic from sharepoint-access-validator/src/windows_cert_signer.ps1.

$ErrorActionPreference = "Stop"

function ConvertTo-Base64Url {
    param([byte[]]$Bytes)

    return [Convert]::ToBase64String($Bytes).
        TrimEnd('=').
        Replace('+', '-').
        Replace('/', '_')
}

$Cert = Get-Item (Join-Path $StorePath $Thumbprint)

if (-not $Cert.HasPrivateKey) {
    throw "Certificate private key unavailable."
}

$RSA = $null

try {
    $RSA = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($Cert)

    if ($null -eq $RSA) {
        throw "RSA private key unavailable."
    }

    $Hash = [System.Security.Cryptography.SHA256]::Create()

    try {
        $CertHash = $Hash.ComputeHash($Cert.RawData)
    }
    finally {
        $Hash.Dispose()
    }

    $Header = @{
        alg = "PS256"
        typ = "JWT"
        "x5t#S256" = ConvertTo-Base64Url $CertHash
    }

    $Now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()

    $Payload = @{
        aud = "https://login.microsoftonline.com/$TenantId/oauth2/v2.0/token"
        iss = $ClientId
        sub = $ClientId
        jti = [Guid]::NewGuid().ToString()
        iat = $Now
        nbf = $Now
        exp = $Now + 300
    }

    $HeaderJson = ConvertTo-Json -InputObject $Header -Compress
    $PayloadJson = ConvertTo-Json -InputObject $Payload -Compress

    $Header64 = ConvertTo-Base64Url ([Text.Encoding]::UTF8.GetBytes($HeaderJson))
    $Payload64 = ConvertTo-Base64Url ([Text.Encoding]::UTF8.GetBytes($PayloadJson))

    $Unsigned = "$Header64.$Payload64"

    $Signature = $RSA.SignData(
        [Text.Encoding]::UTF8.GetBytes($Unsigned),
        [System.Security.Cryptography.HashAlgorithmName]::SHA256,
        [System.Security.Cryptography.RSASignaturePadding]::Pss
    )

    $Signature64 = ConvertTo-Base64Url $Signature

    Write-Output "$Unsigned.$Signature64"
}
finally {
    if ($null -ne $RSA) {
        $RSA.Dispose()
    }
}

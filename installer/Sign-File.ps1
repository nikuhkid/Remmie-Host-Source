param([Parameter(Mandatory=$true)][string]$Path,[Parameter(Mandatory=$true)][ValidatePattern('^[A-Fa-f0-9]{40}$')][string]$Thumbprint)
$ErrorActionPreference='Stop'
$store=[Security.Cryptography.X509Certificates.X509Store]::new('My',[Security.Cryptography.X509Certificates.StoreLocation]::CurrentUser)
$store.Open([Security.Cryptography.X509Certificates.OpenFlags]::ReadOnly)
try{$foundCertificates=$store.Certificates.Find([Security.Cryptography.X509Certificates.X509FindType]::FindByThumbprint,$Thumbprint,$false);if($foundCertificates.Count -ne 1){throw 'Local signing certificate was not found.'};$certificate=$foundCertificates[0]}finally{$store.Close()}
if(-not $certificate.HasPrivateKey -or $certificate.NotAfter -lt (Get-Date)){throw 'The local signing certificate is missing its private key or has expired.'}
$result=Set-AuthenticodeSignature -LiteralPath $Path -Certificate $certificate -HashAlgorithm SHA256
if(-not $result.SignerCertificate -or $result.SignerCertificate.Thumbprint -ne $Thumbprint -or $result.Status -in @('NotSigned','HashMismatch','NotSupportedFileFormat')){throw ('Could not sign '+$Path+': '+$result.StatusMessage)}
Write-Output ('Signed '+[IO.Path]::GetFileName($Path)+' with the local private-development certificate.')

param([Parameter(Mandatory=$true)][string]$Makensis,[string]$Runtime,[string]$Caddy="$PSScriptRoot\..\..\work\caddy-2.11.9\caddy.exe",[string]$Relay="$PSScriptRoot\remmie-relay.exe",[string]$SigningThumbprint,[string]$UpdateChannel,[switch]$Refresh, [string]$ViewerFallback)
$ErrorActionPreference='Stop'
$compiler=(Resolve-Path -LiteralPath $Makensis).Path
& "$PSScriptRoot\Package-App.ps1" -RuntimeSource $Runtime -Caddy $Caddy -Relay $Relay -SigningThumbprint $SigningThumbprint -UpdateChannel $UpdateChannel -Refresh:$Refresh -ViewerFallback $ViewerFallback
$bundle=Join-Path $PSScriptRoot 'dist\RemmieHost'
$version=(Get-Content -LiteralPath "$PSScriptRoot\VERSION" -Raw).Trim()
$output=Join-Path $PSScriptRoot ('dist\Remmie-Host-'+$version+'-windows-x64-setup.exe')
$options=@('/V2',"/DAPP_VERSION=$version","/DPAYLOAD=$bundle","/DOUTPUT=$output")
if($SigningThumbprint){
    $signingShell=[Diagnostics.Process]::GetCurrentProcess().MainModule.FileName
    $options+=@("/DSIGNING_THUMBPRINT=$SigningThumbprint","/DSIGN_SCRIPT=$PSScriptRoot\installer\Sign-File.ps1","/DSIGNING_POWERSHELL=$signingShell")
}
& $compiler @options "$PSScriptRoot\installer\Remmie.nsi"
if($LASTEXITCODE -ne 0){throw 'NSIS installer compilation failed.'}
if($SigningThumbprint){& "$PSScriptRoot\installer\Sign-File.ps1" -Path $output -Thumbprint $SigningThumbprint;Copy-Item -LiteralPath "$PSScriptRoot\installer\Remmie-CodeSigning.cer" -Destination (Join-Path $PSScriptRoot 'dist\Remmie-Host-CodeSigning.cer') -Force}
$hash=(Get-FileHash -LiteralPath $output -Algorithm SHA256).Hash.ToLowerInvariant()
[IO.File]::WriteAllText((Join-Path $PSScriptRoot 'dist\SHA256SUMS.txt'),($hash+'  '+[IO.Path]::GetFileName($output)+[Environment]::NewLine))
Write-Output $output

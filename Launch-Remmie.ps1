param([string]$Python, [string]$Observe)
$ErrorActionPreference = 'Stop'
if (-not $Python) {
    $candidate = Join-Path $PSScriptRoot '..\..\work\remmie-test-env\Scripts\pythonw.exe'
    if (Test-Path -LiteralPath $candidate) { $Python = (Resolve-Path -LiteralPath $candidate).Path }
    else { $Python = (Get-Command pythonw.exe -ErrorAction Stop).Source }
}
$launchArgs = @('-B', '-m', 'remmie.host_app')
if ($Observe) { $launchArgs += @('--observe', ('"' + $Observe + '"')) }
Start-Process -FilePath $Python -ArgumentList $launchArgs -WorkingDirectory $PSScriptRoot -WindowStyle Hidden

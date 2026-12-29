param([Parameter(Mandatory=$true)][string]$Source,[Parameter(Mandatory=$true)][string]$ResultFile)
$ErrorActionPreference='Stop'
$root=[IO.Path]::GetFullPath((Join-Path $env:ProgramFiles 'RemmieHost'))
if(-not $root.StartsWith(([IO.Path]::GetFullPath($env:ProgramFiles)+'\'),[StringComparison]::OrdinalIgnoreCase)){throw 'Unexpected app path.'}
$target=Join-Path $root 'Uninstall-App.ps1'
$manifestPath=Join-Path $root 'bundle-manifest.json'
$manifest=Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
$entry=$manifest.files | Where-Object {$_.path -eq 'Uninstall-App.ps1'}
if(-not $entry -or (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $entry.sha256){throw 'Uninstaller differs from the installed manifest.'}
$backup=Join-Path $root ('.updates\'+[Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $backup | Out-Null
Copy-Item -LiteralPath $target,$manifestPath -Destination $backup
Copy-Item -LiteralPath $Source -Destination $target -Force
$entry.sha256=(Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant()
$entry.bytes=(Get-Item -LiteralPath $target).Length
$manifest | ConvertTo-Json -Depth 7 | Set-Content -LiteralPath $manifestPath -Encoding utf8
@{phase='repaired';servicesRestarted=$false} | ConvertTo-Json | Set-Content -LiteralPath $ResultFile -Encoding utf8

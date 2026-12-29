param([Parameter(Mandatory=$true)][string]$Binary,[Parameter(Mandatory=$true)][string]$ResultFile)
$ErrorActionPreference='Stop'
$root=[IO.Path]::GetFullPath((Join-Path $env:ProgramFiles 'RemmieHost'))
if(-not $root.StartsWith(([IO.Path]::GetFullPath($env:ProgramFiles)+'\'),[StringComparison]::OrdinalIgnoreCase)){throw 'Unexpected update target.'}
$target=Join-Path $root 'RemmieServices.exe'
$manifestPath=Join-Path $root 'bundle-manifest.json'
$manifest=Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
$entry=$manifest.files | Where-Object {$_.path -eq 'RemmieServices.exe'}
if(-not $entry -or (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $entry.sha256){throw 'Installed desktop worker differs from its manifest.'}
$backup=Join-Path $root ('.updates\'+[Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $backup | Out-Null
Copy-Item -LiteralPath $target,$manifestPath -Destination $backup
try{
    Stop-Service -Name RemmieDesktopBroker
    $transport=Get-Service -Name RemmieTransport
    if($transport.Status -ne 'Stopped'){Stop-Service -Name RemmieTransport}
    $deadline=[DateTime]::UtcNow.AddSeconds(10)
    while(Get-CimInstance Win32_Process -Filter "Name = 'RemmieServices.exe'" | Where-Object {$_.ExecutablePath -eq $target}){
        if([DateTime]::UtcNow -gt $deadline){throw 'Worker process has not exited; refusing to replace its binary.'}
        Start-Sleep -Milliseconds 200
    }
    Copy-Item -LiteralPath $Binary -Destination $target -Force
    $entry.sha256=(Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant()
    $entry.bytes=(Get-Item -LiteralPath $target).Length
    $manifest | ConvertTo-Json -Depth 7 | Set-Content -LiteralPath $manifestPath -Encoding utf8
    Start-Service -Name RemmieDesktopBroker
    @{phase='updated'} | ConvertTo-Json | Set-Content -LiteralPath $ResultFile -Encoding utf8
}catch{
    Copy-Item -LiteralPath (Join-Path $backup 'RemmieServices.exe'),(Join-Path $backup 'bundle-manifest.json') -Destination $root -Force
    Start-Service -Name RemmieDesktopBroker -ErrorAction SilentlyContinue
    @{phase='failed';detail=$_.Exception.Message} | ConvertTo-Json | Set-Content -LiteralPath $ResultFile -Encoding utf8
    throw
}

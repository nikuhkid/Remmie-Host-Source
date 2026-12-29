param([string]$PythonBase = "$env:LOCALAPPDATA\Programs\Python\Python312", [string]$Environment = "$PSScriptRoot\..\..\work\remmie-test-env", [string]$Caddy = "$PSScriptRoot\..\..\work\caddy-2.11.9\caddy.exe", [string]$Relay="$PSScriptRoot\remmie-relay.exe", [string]$RuntimeSource, [string]$SigningThumbprint, [string]$UpdateChannel, [switch]$Refresh, [string]$ViewerFallback)
$ErrorActionPreference = 'Stop'
& "$PSScriptRoot\Build-App.ps1"
$bundle = Join-Path $PSScriptRoot 'dist\RemmieHost'
if ((Test-Path -LiteralPath $bundle) -and -not $Refresh) { throw 'A bundle already exists. Use -Refresh to update source/binaries while retaining the verified runtime.' }
New-Item -ItemType Directory -Path $bundle -Force | Out-Null
foreach ($name in @('remmie','viewer','installer')) {
    $destinationDirectory=[IO.Path]::GetFullPath((Join-Path $bundle $name))
    if(-not $destinationDirectory.StartsWith(([IO.Path]::GetFullPath($bundle)+'\'),[StringComparison]::OrdinalIgnoreCase)){throw 'Unexpected package refresh target.'}
    if($Refresh -and (Test-Path -LiteralPath $destinationDirectory)){Remove-Item -LiteralPath $destinationDirectory -Recurse -Force}
    New-Item -ItemType Directory -Path $destinationDirectory -Force | Out-Null
    Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot $name) -File | Where-Object { $_.Extension -in @('.py','.js','.html','.css','.ps1','.txt','.cer') } | Copy-Item -Destination (Join-Path $bundle $name) -Force
}
Copy-Item -LiteralPath "$PSScriptRoot\Remmie Host.exe","$PSScriptRoot\RemmieServices.exe" -Destination $bundle -Force
if($SigningThumbprint){foreach($name in @('Remmie Host.exe','RemmieServices.exe')){& "$PSScriptRoot\installer\Sign-File.ps1" -Path (Join-Path $bundle $name) -Thumbprint $SigningThumbprint}}
Copy-Item -LiteralPath "$PSScriptRoot\Uninstall-App.ps1" -Destination $bundle -Force
Copy-Item -LiteralPath "$PSScriptRoot\VERSION","$PSScriptRoot\requirements.txt" -Destination $bundle -Force
Copy-Item -LiteralPath "$PSScriptRoot\native\Remmie.ico" -Destination (Join-Path $bundle 'Remmie.ico') -Force
Copy-Item -LiteralPath $Caddy -Destination (Join-Path $bundle 'caddy.exe') -Force
if(-not (Test-Path -LiteralPath $Relay -PathType Leaf)){throw 'Build the local relay with Build-Relay.ps1 or supply -Relay before packaging.'}
Copy-Item -LiteralPath $Relay -Destination (Join-Path $bundle 'remmie-relay.exe') -Force
if($SigningThumbprint){& "$PSScriptRoot\installer\Sign-File.ps1" -Path (Join-Path $bundle 'remmie-relay.exe') -Thumbprint $SigningThumbprint}
if(Test-Path -LiteralPath "$PSScriptRoot\build\relay-notices"){
    $noticesTarget=[IO.Path]::GetFullPath((Join-Path $bundle 'relay-notices'))
    if(-not $noticesTarget.StartsWith(([IO.Path]::GetFullPath($bundle)+'\'),[StringComparison]::OrdinalIgnoreCase)){throw 'Unexpected notice refresh target.'}
    if(Test-Path -LiteralPath $noticesTarget){Remove-Item -LiteralPath $noticesTarget -Recurse -Force}
    Copy-Item -LiteralPath "$PSScriptRoot\build\relay-notices" -Destination (Join-Path $bundle 'relay-notices') -Recurse -Force
}
$runtime = Join-Path $bundle 'runtime'
if(-not (Test-Path -LiteralPath $runtime)){
New-Item -ItemType Directory -Path $runtime | Out-Null
if($RuntimeSource){
    $resolvedRuntime=(Resolve-Path -LiteralPath $RuntimeSource).Path
    if(-not (Test-Path -LiteralPath (Join-Path $resolvedRuntime 'python.exe'))){throw 'Runtime source lacks python.exe.'}
    Get-ChildItem -LiteralPath $resolvedRuntime -Force | Where-Object {$_.Name -notin @('Scripts','__pycache__')} | Copy-Item -Destination $runtime -Recurse
}else{
Get-ChildItem -LiteralPath $PythonBase -Force | Where-Object { $_.Name -ne 'Lib' } | Copy-Item -Destination $runtime -Recurse
New-Item -ItemType Directory -Path (Join-Path $runtime 'Lib') | Out-Null
Get-ChildItem -LiteralPath (Join-Path $PythonBase 'Lib') -Force | Where-Object { $_.Name -ne 'site-packages' } | Copy-Item -Destination (Join-Path $runtime 'Lib') -Recurse
Copy-Item -LiteralPath (Join-Path $Environment 'Lib\site-packages') -Destination (Join-Path $runtime 'Lib\site-packages') -Recurse
}
}
# CPython's test certificates and development caches are not application state or runtime requirements.
& (Join-Path $runtime 'python.exe') -B (Join-Path $bundle 'installer\Probe-Runtime.py')
if($LASTEXITCODE -ne 0){throw 'The bundled runtime lacks the pinned dependencies; populate its build environment from requirements.txt before packaging.'}
if($ViewerFallback){
    & (Join-Path $runtime 'python.exe') -I -B "$PSScriptRoot\build_viewer.py" --bundled --viewer-fallback (Resolve-Path -LiteralPath $ViewerFallback).Path
    if($LASTEXITCODE -ne 0){throw 'Viewer fallback configuration failed.'}
}
foreach($relative in @('runtime\Lib\test','runtime\Lib\idlelib\idle_test','runtime\Lib\tkinter\test')){
    $candidate=[IO.Path]::GetFullPath((Join-Path $bundle $relative))
    if(-not $candidate.StartsWith(([IO.Path]::GetFullPath($bundle)+'\'),[StringComparison]::OrdinalIgnoreCase)){throw 'Unexpected runtime trim target.'}
    if(Test-Path -LiteralPath $candidate){Remove-Item -LiteralPath $candidate -Recurse -Force}
}
$version=(Get-Content -LiteralPath "$PSScriptRoot\VERSION" -Raw).Trim()
if($UpdateChannel){
    Copy-Item -LiteralPath (Resolve-Path -LiteralPath $UpdateChannel).Path -Destination (Join-Path $bundle 'update-channel.json') -Force
}elseif(Test-Path -LiteralPath (Join-Path $bundle 'update-channel.json')){
    throw 'Pass -UpdateChannel explicitly when refreshing an update-enabled bundle.'
}
$commit=(& git -C $PSScriptRoot rev-parse HEAD).Trim()
$dirty=[bool](& git -C $PSScriptRoot status --porcelain)
[IO.File]::WriteAllText((Join-Path $bundle 'release.json'),(@{version=$version;sourceCommit=$commit;sourceDirty=$dirty;architecture='x64';builtAt=[DateTime]::UtcNow.ToString('o');signingThumbprint=$SigningThumbprint;signing=if($SigningThumbprint){'self-signed-private'}else{'unsigned'}} | ConvertTo-Json),[Text.UTF8Encoding]::new($false))
& (Join-Path $runtime 'python.exe') -I -B (Join-Path $bundle 'installer\Write-ReleaseMetadata.py')
if($LASTEXITCODE -ne 0){throw 'Release feature metadata generation failed.'}
& (Join-Path $runtime 'python.exe') -I -B (Join-Path $bundle 'installer\Collect-Licenses.py') $bundle
if($LASTEXITCODE -ne 0){throw 'Component licence catalogue generation failed.'}
if($SigningThumbprint){
    foreach($path in @((Join-Path $bundle 'Uninstall-App.ps1'))+@(Get-ChildItem -LiteralPath (Join-Path $bundle 'installer') -Filter '*.ps1' -File | Select-Object -ExpandProperty FullName)){
        & "$PSScriptRoot\installer\Sign-File.ps1" -Path $path -Thumbprint $SigningThumbprint
    }
}
Set-Content -LiteralPath (Join-Path $bundle 'installed.marker') -Value 'RemmieHost-v2' -Encoding ascii
$files = Get-ChildItem -LiteralPath $bundle -Recurse -File | Where-Object { $_.Name -ne 'bundle-manifest.json' } | ForEach-Object {
    [ordered]@{ path = $_.FullName.Substring($bundle.Length + 1); sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant(); bytes = $_.Length }
}
$privateFiles=@($files | Where-Object {$_.path -match '(?i)(^|[\\/])[^\\/]*\.local([\\/\.]|$)|\.(pfx|p12|key|dpapi)$'})
if($privateFiles.Count){throw 'Local state or private-key material was found in the package; refusing to build a release.'}
[ordered]@{ format = 1; files = @($files) } | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $bundle 'bundle-manifest.json') -Encoding utf8
Write-Output $bundle

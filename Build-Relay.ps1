param([Parameter(Mandatory=$true)][string]$Go,[string]$CacheRoot,[string]$Python='python')
$ErrorActionPreference='Stop'
$compiler=(Resolve-Path -LiteralPath $Go).Path
$env:GOTOOLCHAIN='local'
$env:GOMAXPROCS='4'
if($CacheRoot){
    $env:GOCACHE=Join-Path $CacheRoot 'cache'
    $env:GOPATH=Join-Path $CacheRoot 'gopath'
    $env:GOMODCACHE=Join-Path $CacheRoot 'mod'
}
$build=Join-Path $PSScriptRoot 'build'
New-Item -ItemType Directory -Path $build -Force | Out-Null
Push-Location -LiteralPath (Join-Path $PSScriptRoot 'local-relay')
try{
    & $compiler build -p 4 -trimpath -buildvcs=false -o (Join-Path $PSScriptRoot 'remmie-relay.exe') .
    if($LASTEXITCODE -ne 0){throw 'Local relay build failed.'}
    $modules=& $compiler list -m -json all
    if($LASTEXITCODE -ne 0){throw 'Relay dependency inventory failed.'}
    [IO.File]::WriteAllText((Join-Path $build 'relay-modules.local.json'),($modules -join "`n"),[Text.UTF8Encoding]::new($false))
    & $compiler version -m (Join-Path $PSScriptRoot 'remmie-relay.exe') | Set-Content -LiteralPath (Join-Path $build 'relay-build.txt') -Encoding utf8
    & $Python -B (Join-Path $PSScriptRoot 'installer\Collect-RelayNotices.py') --modules (Join-Path $build 'relay-modules.local.json') --build-info (Join-Path $build 'relay-build.txt') --output (Join-Path $build 'relay-notices') --goroot (& $compiler env GOROOT)
    if($LASTEXITCODE -ne 0){throw 'Relay notices collection failed.'}
}finally{Pop-Location}

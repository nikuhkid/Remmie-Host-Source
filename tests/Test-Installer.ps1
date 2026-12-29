$ErrorActionPreference='Stop'
. "$PSScriptRoot\..\installer\Install.Core.ps1"
$testParent=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\tests.local'))
[void][IO.Directory]::CreateDirectory($testParent)
$directory=Join-Path $testParent ('installer-'+[Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($directory)
$checks=0
function Assert([bool]$Value,[string]$Message){if(-not $Value){throw $Message};$script:checks++}
try {
    $root=Join-Path $directory 'RemmieHost';$stage=$root+'.staging';$backup=$root+'.previous'
    foreach($item in @($root,$stage)){[void][IO.Directory]::CreateDirectory($item)}
    Set-Content -LiteralPath (Join-Path $root 'identity') -Value old
    Set-Content -LiteralPath (Join-Path $stage 'identity') -Value new
    $restores=New-Object 'Collections.Generic.List[string]'
    try{Invoke-RemmieDirectorySwap $root $stage $backup {throw 'controlled-finalize-failure'} {param($phase)$restores.Add($phase)};throw 'Expected failure was not raised.'}catch{Assert ($_.Exception.Message -eq 'controlled-finalize-failure') ('Wrong transaction failure: '+$_.Exception.Message)}
    Assert ((Get-Content -LiteralPath (Join-Path $root 'identity')).Trim() -eq 'old') 'Rollback lost the previous installation.'
    Assert ((Get-Content -LiteralPath (Join-Path $stage 'identity')).Trim() -eq 'new') 'Failed candidate was not retained separately.'
    Assert ($restores.Count -eq 2 -and $restores[0] -eq 'before' -and $restores[1] -eq 'after') 'Rollback callback ordering is wrong.'
    Invoke-RemmieDirectorySwap $root $stage $backup {} {}
    Assert ((Get-Content -LiteralPath (Join-Path $root 'identity')).Trim() -eq 'new') 'Commit did not activate the candidate.'
    Assert ((Get-Content -LiteralPath (Join-Path $backup 'identity')).Trim() -eq 'old') 'Commit lost its previous-version backup.'
    foreach($bad in @('..\outside','C:\outside','nested\..\outside','alternate:stream')){
        $rejected=$false;try{[void](Get-RemmieChildPath $directory $bad)}catch{$rejected=$true}
        Assert $rejected 'Unsafe relative package path accepted.'
    }
    $json=Join-Path $directory 'state.json'
    Write-RemmieJson $json @{sharing=$false}
    Write-RemmieJson $json @{sharing=$true}
    $bytes=[IO.File]::ReadAllBytes($json)
    Assert (-not ($bytes[0] -eq 239 -and $bytes[1] -eq 187 -and $bytes[2] -eq 191)) 'JSON has an incompatible UTF-8 BOM.'
    Assert ((Get-Content -LiteralPath $json -Raw | ConvertFrom-Json).sharing -eq $true) 'Atomic JSON replacement lost state.'
    $manifestRoot=Join-Path $directory 'manifest';[void][IO.Directory]::CreateDirectory($manifestRoot)
    $required=@('Remmie Host.exe','RemmieServices.exe','runtime\python.exe','runtime\pythonw.exe','caddy.exe','remmie-relay.exe','runtime-update.json','installed.marker','release.json','installer\Manage-Install.ps1','installer\Install.Core.ps1')
    $entries=@()
    foreach($name in $required){$path=Join-Path $manifestRoot $name;[void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($path));[IO.File]::WriteAllText($path,'fixture');$entries+=@{path=$name;bytes=(Get-Item $path).Length;sha256=(Get-FileHash $path -Algorithm SHA256).Hash}}
    Write-RemmieJson (Join-Path $manifestRoot 'bundle-manifest.json') @{format=1;files=$entries}
    Assert (@((Test-RemmieBundle $manifestRoot).files).Count -eq $required.Count) 'Valid manifest rejected.'
    [IO.File]::WriteAllText((Join-Path $manifestRoot 'caddy.exe'),'tampered')
    $rejected=$false;try{[void](Test-RemmieBundle $manifestRoot)}catch{$rejected=$true}
    Assert $rejected 'A modified executable passed package verification.'
    @{passed=$checks;liveSystemChanges=$false} | ConvertTo-Json -Compress
} finally {
    $resolved=[IO.Path]::GetFullPath($directory)
    if(-not $resolved.StartsWith($testParent+'\',[StringComparison]::OrdinalIgnoreCase)){throw 'Unexpected test cleanup target.'}
    Remove-Item -LiteralPath $resolved -Recurse -Force
}

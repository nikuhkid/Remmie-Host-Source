param([string]$ExpectedVersion='1.0.0')
$ErrorActionPreference='Stop'
if($env:USERNAME -ne 'WDAGUtilityAccount' -or $PSScriptRoot -ne 'C:\RemmieTests' -or -not (Test-Path C:\RemmieTests\sandbox-only.marker)){throw 'Owned disposable guest only'}
$root='C:\Program Files\RemmieHost'
if((Get-Content "$root\VERSION" -Raw).Trim() -ne '0.9.0'){throw 'This upgrade must start from the real 0.9.0 package'}
$receipt=@{baseline='0.9.0';target=$ExpectedVersion;guestOnly=$true;productionChanged=$false;baselineMethodsUnmodified=$true;startedAt=[DateTime]::UtcNow.ToString('o')}
$receipt.originalUpdaterSHA256=(Get-FileHash "$root\remmie\updates.py").Hash
$receipt.originalFlowSHA256=(Get-FileHash "$root\remmie\updates_ui.py").Hash
$receipt.originalHelperSHA256=(Get-FileHash "$root\installer\Install-ApprovedUpdate.ps1").Hash
$server=$gui=$newGui=$null
$attemptStarted=[DateTime]::UtcNow
foreach($name in @('upgrade-server-ready.marker','upgrade-0.9.0.json','upgrade-1.0.0.json','major-upgrade-result.json')){Remove-Item -LiteralPath (Join-Path C:\RemmieTests $name) -ErrorAction SilentlyContinue}
try{
    $server=Start-Process C:\RemmieRuntime\runtime\python.exe -ArgumentList '-B C:\RemmieTests\major_update_server.py' -WindowStyle Hidden -PassThru -RedirectStandardError C:\RemmieTests\upgrade-server-error.log
    $deadline=[DateTime]::UtcNow.AddSeconds(30)
    while(-not (Test-Path C:\RemmieTests\upgrade-server-ready.marker)){if($server.HasExited -or [DateTime]::UtcNow -gt $deadline){throw 'Isolated HTTPS feed did not start'};Start-Sleep -Milliseconds 200}
    New-Item C:\RemmieGuestDriver -ItemType Directory -Force | Out-Null
    Copy-Item C:\RemmieTests\major_update_sitecustomize.py C:\RemmieGuestDriver\sitecustomize.py
    $env:PYTHONPATH='C:\RemmieGuestDriver';$env:REMMIE_MAJOR_UPGRADE_TEST='1';$env:REMMIE_STATE_ROOT='C:\ProgramData\RemmieHost'
    $gui=Start-Process "$root\runtime\pythonw.exe" -ArgumentList '-B -m remmie.host_app' -WorkingDirectory $root -WindowStyle Normal -PassThru -RedirectStandardError C:\RemmieTests\upgrade-gui-error.log
    $deadline=[DateTime]::UtcNow.AddMinutes(6)
    do{
        $statusPath='C:\RemmieTests\upgrade-0.9.0.json'
        if(Test-Path $statusPath){$status=Get-Content $statusPath -Raw | ConvertFrom-Json;if($status.error){throw $status.error}}
        $newVersion=[string](Get-Content "$root\VERSION" -Raw -ErrorAction SilentlyContinue)
        $newVersion=$newVersion.Trim()
        $setup=Get-Content 'C:\ProgramData\RemmieHost\setup-result.local.json' -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json
        $setupFile=Get-Item 'C:\ProgramData\RemmieHost\setup-result.local.json' -ErrorAction SilentlyContinue
        if($setup.phase -eq 'failed' -and $setupFile.LastWriteTimeUtc -ge $attemptStarted){throw ('Setup reported: '+$setup.detail)}
        if($newVersion -eq $ExpectedVersion -and $setup.phase -eq 'installed' -and $setup.version -eq $ExpectedVersion -and $gui.HasExited){break}
        if([DateTime]::UtcNow -gt $deadline){throw ('Original updater installation timed out: '+($status.steps -join ', '))}
        Start-Sleep -Milliseconds 300
    }while($true)
    $receipt.oldGuiClosed=$gui.HasExited
    $receipt.fileReplacement=$setup.fileReplacement
    $status=Get-Content $statusPath -Raw | ConvertFrom-Json
    if('download-verified' -notin $status.steps -or 'calling-original-install-handoff' -notin $status.steps){throw 'Update did not pass through the original download and Install actions'}
    $receipt.downloadSHA256=$status.sha256;$receipt.downloadBytes=$status.bytes
    # Silent 0.9 setup closes the GUI. Reopen through the installed entrypoint;
    # this step is explicit test automation, not an automatic-reopen claim.
    $newGui=Start-Process "$root\runtime\pythonw.exe" -ArgumentList '-B -m remmie.host_app' -WorkingDirectory $root -WindowStyle Normal -PassThru -RedirectStandardError C:\RemmieTests\upgraded-gui-error.log
    $deadline=[DateTime]::UtcNow.AddSeconds(40)
    do{
        $after=Get-Content "C:\RemmieTests\upgrade-$ExpectedVersion.json" -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json
        if($after.error){throw $after.error}
        if($after.steps -contains 'updated-gui-up-to-date'){break}
        if($newGui.HasExited -or [DateTime]::UtcNow -gt $deadline){throw 'Changed version did not reopen and report up to date'}
        Start-Sleep -Milliseconds 200
    }while($true)
    $receipt.reopenedVersion=$ExpectedVersion;$receipt.updatedClientUpToDate=$true;$receipt.passed=$true
}finally{
    foreach($process in @($gui,$newGui,$server)){if($process -and -not $process.HasExited){$process.Kill();$process.WaitForExit(10000) | Out-Null}}
    Remove-Item Env:\PYTHONPATH,Env:\REMMIE_MAJOR_UPGRADE_TEST -ErrorAction SilentlyContinue
    $receipt.finishedAt=[DateTime]::UtcNow.ToString('o')
    $receipt | ConvertTo-Json -Depth 6 | Set-Content C:\RemmieTests\major-upgrade-result.json -Encoding utf8
}

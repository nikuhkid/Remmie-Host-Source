param([switch]$ResumeBaseline)
$ErrorActionPreference='Stop'
if($env:USERNAME -ne 'WDAGUtilityAccount' -or $PSScriptRoot -ne 'C:\RemmieTests' -or -not (Test-Path C:\RemmieTests\sandbox-only.marker)){throw 'Disposable Sandbox only'}
$root='C:\Program Files\RemmieHost';$data='C:\ProgramData\RemmieHost'
$report=@{passed=$false;baseline='1.0.0';target='1.0.1';guestOnly=$true;checks=@();startedAt=[DateTime]::UtcNow.ToString('o')}
function Save{
    for($attempt=0;$attempt -lt 40;$attempt++){
        try{$report | ConvertTo-Json -Depth 7 | Set-Content C:\RemmieTests\feedback-result.json -Encoding utf8;return}
        catch [IO.IOException]{Start-Sleep -Milliseconds 25}
    }
    throw 'Could not save the test report after temporary shared-folder contention'
}
function Check([bool]$value,[string]$name){if(-not $value){throw $name};$report.checks+=@{name=$name;passed=$true};Save}
$server=$old=$null
try{
    if(-not $ResumeBaseline){
        Check (-not (Test-Path $root)) 'disposable machine starts without Remmie'
        $setup=Start-Process C:\RemmiePrevious\Remmie-Host-1.0.0-windows-x64-setup.exe -ArgumentList /S -WindowStyle Hidden -PassThru
        $handle=$setup.Handle
        if(-not $setup.WaitForExit(300000) -or $setup.ExitCode -ne 0){throw 'Original 1.0.0 setup failed'}
    }
    Check ((Get-Content "$root\VERSION" -Raw).Trim() -eq '1.0.0') 'exact original 1.0.0 is installed'
    foreach($name in @('remmie\updates.py','remmie\updates_ui.py','installer\Install-ApprovedUpdate.ps1')){
        Check ((Get-FileHash (Join-Path $root $name)).Hash -eq (Get-FileHash (Join-Path 'C:\RemmiePrevious\RemmieHost' $name)).Hash) ('original update method is unchanged: '+$name)
    }
    $report.originalHelperSHA256=(Get-FileHash "$root\installer\Install-ApprovedUpdate.ps1").Hash
    $report.originalUpdaterSHA256=(Get-FileHash "$root\remmie\updates.py").Hash
    $report.originalFlowSHA256=(Get-FileHash "$root\remmie\updates_ui.py").Hash
    $env:REMMIE_STATE_ROOT=$data
    & "$root\runtime\python.exe" -B -c @'
import secrets,sys
from pathlib import Path
sys.path.insert(0,'C:/Program Files/RemmieHost')
from remmie.host_control import Control
from remmie.host_config import save
from remmie.session import Password
c=Control(Path('C:/Program Files/RemmieHost'));value=c.configuration()
value['access']['password_verifier']=Password(secrets.token_urlsafe(24)).record()
save(c.config_path,value)
'@
    if($LASTEXITCODE -ne 0){throw 'Guest settings fixture failed'}
    $settingsHash=(Get-FileHash "$data\app.local\settings.local.json").Hash
    $server=Start-Process C:\RemmieRuntime\runtime\python.exe -ArgumentList '-B C:\RemmieTests\major_update_server.py' -WindowStyle Hidden -PassThru -RedirectStandardError C:\RemmieTests\server-error.log
    $deadline=[DateTime]::UtcNow.AddSeconds(35)
    while(-not (Test-Path C:\RemmieTests\upgrade-server-ready.marker)){if($server.HasExited -or [DateTime]::UtcNow -gt $deadline){throw 'Owned HTTPS fixture failed'};Start-Sleep -Milliseconds 200}
    New-Item C:\RemmieGuestDriver -ItemType Directory -Force | Out-Null
    Copy-Item C:\RemmieTests\feedback_update_sitecustomize.py C:\RemmieGuestDriver\sitecustomize.py
    $env:PYTHONPATH='C:\RemmieGuestDriver';$env:REMMIE_FEEDBACK_UPGRADE_TEST='1';$env:REMMIE_STATE_ROOT=$data
    $old=Start-Process "$root\runtime\pythonw.exe" -ArgumentList '-B -m remmie.host_app' -WorkingDirectory $root -WindowStyle Normal -PassThru -RedirectStandardError C:\RemmieTests\old-gui-error.log
    $deadline=[DateTime]::UtcNow.AddMinutes(7)
    do{
        $guiState=Get-Content C:\RemmieTests\original-gui-upgrade.json -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json
        if($guiState.error){throw $guiState.error}
        $visible=@(Get-Process | Where-Object {$_.MainWindowTitle -like 'Remmie Host 1.0.1*'})
        if($visible.Count){$report.progressWindowSeen=$true;$report.windowTitles=@($visible | Select-Object -ExpandProperty MainWindowTitle);Save}
        $after=Get-Content "$data\update-reopen.local.json" -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json
        if($after.phase -eq 'reopen-failed'){$report.reopenFailure=$after.detail;Save;throw $after.detail}
        if($after.phase -eq 'reopened'){break}
        if([DateTime]::UtcNow -gt $deadline){throw 'Update/reopen deadline expired'}
        Start-Sleep -Milliseconds 250
    }while($true)
    Check ([bool]$report.progressWindowSeen) 'original silent-helper handoff shows the update window'
    Check ($old.HasExited) 'setup closes the original application'
    Check ((Get-Content "$root\VERSION" -Raw).Trim() -eq '1.0.1') 'new version is installed'
    Check ($after.version -eq '1.0.1' -and [bool](Get-Process -Id $after.pid -ErrorAction SilentlyContinue)) 'installer automatically reopens the new application without test-driver assistance'
    $report.reopenedPid=$after.pid
    Check ((Get-FileHash "$data\app.local\settings.local.json").Hash -eq $settingsHash) 'password and settings are preserved byte-for-byte'
    Check ((Get-Content "$data\app.local\desired.local.json" -Raw | ConvertFrom-Json).sharing -eq $false) 'reopening never starts deliberately stopped sharing'
    $report.readyForVisualReview=$true;Save
    'Inspect update completion and reopened host; then create continue.marker.' | Set-Content C:\RemmieTests\ready-for-visual.marker
    $deadline=[DateTime]::UtcNow.AddMinutes(15)
    while(-not (Test-Path C:\RemmieTests\continue.marker)){if([DateTime]::UtcNow -gt $deadline){throw 'Visual review deadline expired'};Start-Sleep -Milliseconds 300}
    $deadline=[DateTime]::UtcNow.AddSeconds(40)
    do{
        $helpers=@(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object {$_.CommandLine -like '*Install-ApprovedUpdate.ps1*'})
        $results=@(Get-ChildItem 'C:\Program Files\RemmieHostUpdates' -Filter result.json -File -Recurse | ForEach-Object {Get-Content $_.FullName -Raw | ConvertFrom-Json})
        if($helpers.Count -eq 0 -and $results.Count -eq 1){break}
        if([DateTime]::UtcNow -gt $deadline){throw 'Original updater did not finish while the new application stayed open'}
        Start-Sleep -Milliseconds 200
    }while($true)
    Check ($results[0].exitCode -eq 0) 'original updater records a successful Setup exit'
    Check ([bool](Get-Process -Id $after.pid -ErrorAction SilentlyContinue)) 'original helper exits while the reopened app remains running'
    Check (-not (Get-ChildItem 'C:\Program Files\RemmieHostUpdates' -Filter '*setup.exe' -File -Recurse)) 'original helper removes its temporary staged installer'
    Check ((Get-Content "$root\update-build.json" -Raw | ConvertFrom-Json).display_version -eq '1.0.1') 'new signed update ordering is installed'
    $report.passed=$true
}catch{$report.error=$_.Exception.Message}
finally{$report.finishedAt=[DateTime]::UtcNow.ToString('o');Save}

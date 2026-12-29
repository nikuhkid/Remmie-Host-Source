$ErrorActionPreference='Stop'
if($env:USERNAME -ne 'WDAGUtilityAccount' -or -not (Test-Path C:\RemmieTests\sandbox-only.marker)){throw 'Disposable guest only'}
foreach($p in @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object {$_.ExecutablePath -eq 'C:\Program Files\RemmieHost\runtime\pythonw.exe' -and $_.CommandLine -like '*-m remmie.host_app*'})){Stop-Process -Id $p.ProcessId -Force}
$compiler="$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $compiler /nologo /target:exe /platform:x64 /reference:System.Web.Extensions.dll /reference:Microsoft.CSharp.dll /out:C:\RemmieTests\ExplorerLaunchSmoke.exe C:\RemmieTests\ExplorerLaunchSmoke.cs C:\RemmieSource\native\UpdateRelaunch.cs
if($LASTEXITCODE -ne 0){throw 'Native smoke fixture did not compile'}
$start=[DateTime]::UtcNow
$p=Start-Process C:\RemmieTests\ExplorerLaunchSmoke.exe -WindowStyle Hidden -Wait -PassThru -RedirectStandardError C:\RemmieTests\explorer-smoke-error.log
$seconds=([DateTime]::UtcNow-$start).TotalSeconds
Start-Sleep -Seconds 2
$gui=@(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object {$_.ExecutablePath -eq 'C:\Program Files\RemmieHost\runtime\pythonw.exe' -and $_.CommandLine -like '*-m remmie.host_app --updated*'})
@{passed=($p.ExitCode -eq 0 -and $seconds -lt 15 -and $gui.Count -eq 1);exitCode=$p.ExitCode;waitSeconds=$seconds;runningGuiCount=$gui.Count;error=[string](Get-Content C:\RemmieTests\explorer-smoke-error.log -Raw)} | ConvertTo-Json | Set-Content C:\RemmieTests\explorer-smoke.json

[CmdletBinding(SupportsShouldProcess=$true)]
param([switch]$RemoveLocalSettings)
$ErrorActionPreference='Stop'
if($WhatIfPreference){Write-Output 'What if: stop sharing and remove the Remmie app, services, firewall rules and shortcut; retain local settings unless -RemoveLocalSettings is specified.';return}
$nativeUninstaller=Join-Path $PSScriptRoot 'Uninstall.exe'
if(Test-Path -LiteralPath $nativeUninstaller){
    $options=if($RemoveLocalSettings){@('/REMOVESTATE=1')}else{@()}
    if($options.Count){Start-Process -FilePath $nativeUninstaller -ArgumentList $options -Wait}else{Start-Process -FilePath $nativeUninstaller -Wait}
    return
}
if(-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)){
    $arguments=@('-NoProfile','-ExecutionPolicy','Bypass','-File',('"'+$PSCommandPath+'"'))
    if($RemoveLocalSettings){$arguments+='-RemoveLocalSettings'}
    Start-Process -FilePath powershell.exe -Verb RunAs -WindowStyle Hidden -ArgumentList $arguments -Wait
    return
}
$install=[IO.Path]::GetFullPath((Join-Path $env:ProgramFiles 'RemmieHost'))
$data=[IO.Path]::GetFullPath((Join-Path $env:ProgramData 'RemmieHost'))
if (-not (Test-Path -LiteralPath (Join-Path $install 'installed.marker'))) { throw 'No recognized Remmie Host installation exists.' }
if (-not $install.StartsWith(([IO.Path]::GetFullPath($env:ProgramFiles)+'\'),[StringComparison]::OrdinalIgnoreCase)) { throw 'Unexpected installation target.' }
if (-not $data.StartsWith(([IO.Path]::GetFullPath($env:ProgramData)+'\'),[StringComparison]::OrdinalIgnoreCase)) { throw 'Unexpected settings target.' }
if (-not $PSCmdlet.ShouldProcess($install,'Stop sharing and uninstall Remmie services and app')) { return }
$windows=Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe'" | Where-Object { $_.ExecutablePath -eq (Join-Path $install 'runtime\pythonw.exe') -and $_.CommandLine -like '*remmie.host_app*' }
foreach($window in $windows){$process=Get-Process -Id $window.ProcessId;[void]$process.CloseMainWindow();if(-not $process.WaitForExit(15000)){throw 'Close the Remmie Host window, then retry uninstall.'}}
foreach($name in @('RemmieDesktopBroker','RemmieTransport')) {
    $service=Get-Service -Name $name -ErrorAction SilentlyContinue
    if($service -and $service.Status -ne 'Stopped'){Stop-Service -Name $name}
    & sc.exe delete $name | Out-Null
}
Remove-NetFirewallRule -Name 'RemmieHost-HTTPS' -ErrorAction SilentlyContinue
Remove-NetFirewallRule -Name 'RemmieHost-WebRTC' -ErrorAction SilentlyContinue
Remove-NetFirewallRule -Name 'RemmieHost-Tailscale-HTTPS' -ErrorAction SilentlyContinue
Remove-NetFirewallRule -Name 'RemmieHost-Tailscale-WebRTC' -ErrorAction SilentlyContinue
Remove-NetFirewallRule -Name 'RemmieHost-Tailscale-RelayHTTPS' -ErrorAction SilentlyContinue
Remove-Item -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\RemmieHost' -ErrorAction SilentlyContinue
$link=Join-Path ([Environment]::GetFolderPath('Desktop')) 'Remmie Host.lnk'
if(Test-Path -LiteralPath $link){$shell=New-Object -ComObject WScript.Shell;if($shell.CreateShortcut($link).TargetPath -eq (Join-Path $install 'Remmie Host.exe')){Remove-Item -LiteralPath $link}}
Remove-Item -LiteralPath $install -Recurse -Force
if($RemoveLocalSettings -and $PSCmdlet.ShouldProcess($data,'Delete local settings, certificate storage and logs')){Remove-Item -LiteralPath $data -Recurse -Force}

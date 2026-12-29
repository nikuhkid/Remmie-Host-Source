param([string]$Previous = "$PSScriptRoot\..\Remmie Host App")
$ErrorActionPreference='Stop'
$bundle=Join-Path $PSScriptRoot 'dist\RemmieHost'
if(-not (Test-Path -LiteralPath (Join-Path $bundle 'bundle-manifest.json'))){ & "$PSScriptRoot\Package-App.ps1" }
$previousRoot=(Resolve-Path -LiteralPath $Previous).Path
$python=(Resolve-Path -LiteralPath "$PSScriptRoot\..\..\work\remmie-test-env\Scripts\python.exe").Path
$record=Get-Content -LiteralPath (Join-Path $previousRoot 'direct.local\runtime.local.json') -Raw | ConvertFrom-Json
$owner=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$state=Join-Path $PSScriptRoot 'installation.local'
New-Item -ItemType Directory -Path $state -Force | Out-Null
$result=Join-Path $state 'system.local.json'
$arguments=@('-NoProfile','-ExecutionPolicy','Bypass','-File',('"'+$PSScriptRoot+'\Install-System.ps1"'),'-Bundle',('"'+$bundle+'"'),'-OwnerSid',$owner,'-LocalAddress',$record.lan_address,'-ResultFile',('"'+$result+'"'))
$installer=Start-Process -FilePath powershell.exe -Verb RunAs -WindowStyle Hidden -ArgumentList $arguments -PassThru
$installer.WaitForExit()
if(-not (Test-Path -LiteralPath $result)){throw 'Installer did not produce a result; Windows administrator approval may have been cancelled.'}
$status=Get-Content -LiteralPath $result -Raw | ConvertFrom-Json
if($status.phase -ne 'installed'){throw ("System installation failed: "+$status.detail)}
$installed=Join-Path $env:ProgramFiles 'RemmieHost'
$data=Join-Path $env:ProgramData 'RemmieHost'
Push-Location -LiteralPath $PSScriptRoot
try{
    & $python -B -m remmie.install_handoff --previous $previousRoot --installed $installed --data $data
    if($LASTEXITCODE -ne 0){throw 'Installed-host handoff failed; check the local result and previous host.'}
}finally{Pop-Location}
$shell=New-Object -ComObject WScript.Shell
$shortcut=$shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'Remmie Host.lnk'))
$shortcut.TargetPath=Join-Path $installed 'Remmie Host.exe';$shortcut.WorkingDirectory=$installed;$shortcut.Save()
Start-Process -FilePath (Join-Path $installed 'Remmie Host.exe') -WorkingDirectory $installed -WindowStyle Hidden
Write-Output 'Remmie Host installed and ready.'

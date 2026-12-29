param(
    [ValidateSet('Install','Uninstall','Inspect')][string]$Action='Inspect',
    [string]$Bundle,
    [string]$ResultFile,
    [ValidateSet('Keep','Enabled','Disabled')][string]$Boot='Keep',
    [switch]$DesktopShortcut,
    [switch]$RemoveLocalSettings
)
$ErrorActionPreference='Stop'
. "$PSScriptRoot\Install.Core.ps1"
$installRoot=[IO.Path]::GetFullPath((Join-Path $env:ProgramFiles 'RemmieHost'))
$dataRoot=[IO.Path]::GetFullPath((Join-Path $env:ProgramData 'RemmieHost'))
$uninstallKey='HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\RemmieHost'
$desiredPath=Join-Path $dataRoot 'app.local\desired.local.json'
$services=@('RemmieDesktopBroker','RemmieTransport')

function Report($value){if($ResultFile){Write-RemmieJson $ResultFile $value};$value | ConvertTo-Json -Depth 5 -Compress | Write-Output}
function NativeCheck {if($LASTEXITCODE -ne 0){throw ('Windows command failed: '+$LASTEXITCODE)}}
function Assert-Targets {
    if($installRoot -ne (Join-Path $env:ProgramFiles 'RemmieHost') -or $dataRoot -ne (Join-Path $env:ProgramData 'RemmieHost')){throw 'Unexpected installation roots.'}
    [void](Get-RemmieChildPath $env:ProgramFiles 'RemmieHost')
    [void](Get-RemmieChildPath $env:ProgramData 'RemmieHost')
}
function Read-JsonOrNull([string]$path){if(Test-Path -LiteralPath $path){return Get-Content -LiteralPath $path -Raw | ConvertFrom-Json};return $null}
function Stop-RemmieServices {
    foreach($name in $services){
        $service=Get-Service -Name $name -ErrorAction SilentlyContinue
        if($service -and $service.Status -ne 'Stopped'){
            if($service.Status -ne 'StopPending'){$service.Stop()}
            $service.WaitForStatus([ServiceProcess.ServiceControllerStatus]::Stopped,[TimeSpan]::FromSeconds(100))
        }
    }
}
function Close-RemmieWindow {
    $pythonw=Join-Path $installRoot 'runtime\pythonw.exe'
    foreach($entry in @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object {$_.ExecutablePath -eq $pythonw -and $_.CommandLine -like '*-m remmie.host_app*'})){
        $process=Get-Process -Id $entry.ProcessId -ErrorAction SilentlyContinue
        if($process){
            [void]$process.CloseMainWindow()
            if(-not $process.WaitForExit(20000)){
                # Close-to-tray intentionally ignores an ordinary window close.
                # Setup has explicit approval to replace the app. Terminate only
                # this verified installed GUI, never the broker or watcher here.
                $current=Get-CimInstance Win32_Process -Filter ('ProcessId='+$entry.ProcessId)
                if($current -and $current.ExecutablePath -eq $pythonw -and $current.CommandLine -like '*-m remmie.host_app*'){
                    $process.Kill()
                    if(-not $process.WaitForExit(10000)){throw 'The installed Remmie Host window could not be closed for Setup.'}
                }
            }
        }
    }
}
function Assert-ExistingInstallation {
    if(-not (Test-Path -LiteralPath (Join-Path $installRoot 'installed.marker'))){throw 'The existing directory is not a recognized Remmie installation.'}
    $config=Read-JsonOrNull (Join-Path $installRoot 'service.json')
    if(-not $config -or -not $config.owner_sid){throw 'The existing installation has no recognized owner.'}
    [void][Security.Principal.SecurityIdentifier]::new($config.owner_sid)
    foreach($name in $services){
        $service=Get-CimInstance Win32_Service -Filter "Name='$name'"
        $expected='"'+(Join-Path $installRoot 'RemmieServices.exe')+'"'
        if($name -eq 'RemmieTransport'){$expected+=' --transport'}
        if(-not $service -or $service.PathName -ne $expected){throw ('Unexpected service registration: '+$name)}
        if(($name -eq 'RemmieDesktopBroker' -and $service.StartName -ne 'LocalSystem') -or ($name -eq 'RemmieTransport' -and $service.StartName -ne 'NT SERVICE\RemmieTransport')){throw 'Unexpected Remmie service account.'}
    }
    return $config
}

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Security.Principal;
public static class RemmieReleaseNative {
 [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern IntPtr OpenSCManager(string m,string d,uint a);
 [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern IntPtr CreateService(IntPtr m,string n,string d,uint a,uint t,uint s,uint e,string b,string g,IntPtr tag,string dep,string user,string password);
 [DllImport("advapi32.dll")] static extern bool CloseServiceHandle(IntPtr h);
 [DllImport("wtsapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool WTSQuerySessionInformation(IntPtr server,int session,int kind,out IntPtr data,out int bytes);
 [DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr data);
 static string SessionString(int kind) {IntPtr p;int n;if(!WTSQuerySessionInformation(IntPtr.Zero,System.Diagnostics.Process.GetCurrentProcess().SessionId,kind,out p,out n))throw new System.ComponentModel.Win32Exception();try{return Marshal.PtrToStringUni(p);}finally{WTSFreeMemory(p);}}
 public static string InteractiveOwner() {string user=SessionString(5),domain=SessionString(7);if(String.IsNullOrEmpty(user))throw new InvalidOperationException("Sign in to Windows before installing Remmie.");return ((SecurityIdentifier)new NTAccount(domain,user).Translate(typeof(SecurityIdentifier))).Value;}
 public static void Create(string name,string binary,string user,uint start) {if(String.IsNullOrEmpty(user))user=null;IntPtr m=OpenSCManager(null,null,3);if(m==IntPtr.Zero)throw new System.ComponentModel.Win32Exception();try{IntPtr s=CreateService(m,name,name,0xF01FF,0x10,start,1,binary,null,IntPtr.Zero,null,user,null);if(s==IntPtr.Zero)throw new System.ComponentModel.Win32Exception();CloseServiceHandle(s);}finally{CloseServiceHandle(m);}}
}
'@

function Get-LocalAddress {
    $config=Get-NetIPConfiguration | Where-Object {$_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up'} | Sort-Object {$_.NetIPv4Interface.InterfaceMetric} | Select-Object -First 1
    $address=@($config.IPv4Address | Where-Object {$_.IPAddress -notlike '169.254.*' -and $_.IPAddress -ne '127.0.0.1'}) | Select-Object -First 1
    if(-not $address){throw 'No active IPv4 network with a default gateway was found. Connect the PC to a network, then run Setup again.'}
    return $address.IPAddress
}
function Grant-InstallAccess([string]$Root,[string]$Owner) {
    & icacls.exe $Root '/inheritance:r' '/grant:r' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null;NativeCheck
}
function Configure-Services([string]$Owner,[bool]$EnableBoot) {
    $binary='"'+(Join-Path $installRoot 'RemmieServices.exe')+'"'
    if(-not (Get-Service -Name RemmieTransport -ErrorAction SilentlyContinue)){[RemmieReleaseNative]::Create('RemmieTransport',$binary+' --transport','NT SERVICE\RemmieTransport',3)}
    if(-not (Get-Service -Name RemmieDesktopBroker -ErrorAction SilentlyContinue)){[RemmieReleaseNative]::Create('RemmieDesktopBroker',$binary,$null,3)}
    Set-Service -Name RemmieDesktopBroker -StartupType $(if($EnableBoot){'Automatic'}else{'Manual'})
    $descriptor=(& sc.exe sdshow RemmieDesktopBroker | Where-Object {$_ -like 'D:*'}) -join ''
    if(-not $descriptor){throw 'Could not read broker permissions.'}
    $ace='(A;;LCRPLORC;;;'+$Owner+')'
    if(-not $descriptor.Contains($ace)){if($descriptor.Contains('S:')){$descriptor=$descriptor.Insert($descriptor.IndexOf('S:'),$ace)}else{$descriptor+=$ace}}
    & sc.exe sdset RemmieDesktopBroker $descriptor | Out-Null;NativeCheck
    $transportSid=([Security.Principal.NTAccount]'NT SERVICE\RemmieTransport').Translate([Security.Principal.SecurityIdentifier]).Value
    & icacls.exe $installRoot '/grant' "*$($transportSid):(OI)(CI)RX" | Out-Null;NativeCheck
    & icacls.exe $dataRoot '/inheritance:r' '/grant:r' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' "*$($Owner):(OI)(CI)M" "*$($transportSid):(OI)(CI)M" | Out-Null;NativeCheck
    & sc.exe failure RemmieDesktopBroker reset= 86400 actions= restart/20000/restart/20000/restart/60000 | Out-Null;NativeCheck
    & sc.exe failureflag RemmieDesktopBroker 1 | Out-Null;NativeCheck
}
function Set-Firewall([string]$LocalAddress) {
    # Existing Tailscale rules keep the owner's saved address scopes on upgrade.
    foreach($name in @('RemmieHost-HTTPS','RemmieHost-WebRTC','RemmieHost-LocalRelay-HTTPS')){Remove-NetFirewallRule -Name $name -ErrorAction SilentlyContinue}
    New-NetFirewallRule -Name 'RemmieHost-HTTPS' -DisplayName 'Remmie Host HTTPS' -Direction Inbound -Action Allow -Program (Join-Path $installRoot 'caddy.exe') -Protocol TCP -LocalPort 443 -LocalAddress $LocalAddress -Profile Any | Out-Null
    New-NetFirewallRule -Name 'RemmieHost-WebRTC' -DisplayName 'Remmie Host WebRTC UDP' -Direction Inbound -Action Allow -Program (Join-Path $installRoot 'runtime\python.exe') -Protocol UDP -LocalPort '1024-65535' -LocalAddress $LocalAddress -Profile Any | Out-Null
    if(Test-Path -LiteralPath (Join-Path $installRoot 'remmie-relay.exe')){
        New-NetFirewallRule -Name 'RemmieHost-LocalRelay-HTTPS' -DisplayName 'Remmie Host local relay HTTPS and TURN' -Direction Inbound -Action Allow -Program (Join-Path $installRoot 'remmie-relay.exe') -Protocol TCP -LocalPort 443 -LocalAddress $LocalAddress -Profile Any | Out-Null
    }
}
function Set-Shortcut([string]$Path,[bool]$Enabled) {
    $shell=New-Object -ComObject WScript.Shell
    if($Enabled){
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Path))
        $link=$shell.CreateShortcut($Path);$link.TargetPath=Join-Path $installRoot 'Remmie Host.exe';$link.WorkingDirectory=$installRoot;$link.IconLocation=(Join-Path $installRoot 'Remmie Host.exe')+',0';$link.Save()
    }elseif(Test-Path -LiteralPath $Path){if($shell.CreateShortcut($Path).TargetPath -eq (Join-Path $installRoot 'Remmie Host.exe')){Remove-Item -LiteralPath $Path}}
}
function Register-App($Release) {
    New-Item -Path $uninstallKey -Force | Out-Null
    $properties=@{DisplayName='Remmie Host';DisplayVersion=$Release.version;Publisher='Remmie';InstallLocation=$installRoot;DisplayIcon=(Join-Path $installRoot 'Remmie Host.exe');UninstallString=('"'+(Join-Path $installRoot 'Uninstall.exe')+'"');QuietUninstallString=('"'+(Join-Path $installRoot 'Uninstall.exe')+'" /S');InstallDate=(Get-Date -Format 'yyyyMMdd');URLInfoAbout='https://github.com/nikuhkid/Remmie-Host'}
    foreach($key in $properties.Keys){New-ItemProperty -Path $uninstallKey -Name $key -Value $properties[$key] -PropertyType String -Force | Out-Null}
    foreach($key in @('NoModify','NoRepair')){New-ItemProperty -Path $uninstallKey -Name $key -Value 1 -PropertyType DWord -Force | Out-Null}
}
function Remove-RecognizedDirectory([string]$Path,[string]$Parent,[string]$Prefix) {
    $resolved=[IO.Path]::GetFullPath($Path)
    if([IO.Path]::GetDirectoryName($resolved) -ne [IO.Path]::GetFullPath($Parent).TrimEnd('\') -or -not [IO.Path]::GetFileName($resolved).StartsWith($Prefix,[StringComparison]::OrdinalIgnoreCase)){throw 'Cleanup path outside expected installation scope.'}
    if(-not (Test-Path -LiteralPath (Join-Path $resolved 'installed.marker'))){throw 'Cleanup target lacks the Remmie marker.'}
    [void](Get-RemmieChildPath $resolved 'installed.marker')
    Remove-Item -LiteralPath $resolved -Recurse -Force
}

try {
    Assert-Targets
    if($Action -eq 'Inspect'){
        if($Bundle){$manifest=Test-RemmieBundle $Bundle;Report @{phase='verified';files=@($manifest.files).Count}}
        else{Report @{phase='inspection';installed=(Test-Path -LiteralPath (Join-Path $installRoot 'installed.marker'))}}
        exit 0
    }
    if(-not [Environment]::Is64BitProcess){throw 'Use the 64-bit Windows installer.'}
    if(-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)){throw 'Windows administrator approval is required.'}
    $installerLock=[Threading.Mutex]::new($false,'Global\RemmieHostInstaller')
    try{$ownsInstallerLock=$installerLock.WaitOne(0)}catch [Threading.AbandonedMutexException]{$ownsInstallerLock=$true}
    if(-not $ownsInstallerLock){throw 'Another Remmie setup or uninstall operation is already running.'}
    $existing=Test-Path -LiteralPath $installRoot
    $oldConfig=if($existing){Assert-ExistingInstallation}else{$null}
    $startLink=Join-Path ([Environment]::GetFolderPath('CommonPrograms')) 'Remmie Host.lnk'
    $desktopLink=Join-Path ([Environment]::GetFolderPath('CommonDesktopDirectory')) 'Remmie Host.lnk'
    if($Action -eq 'Uninstall'){
        if(-not $existing){throw 'Remmie Host is not installed.'}
        Write-RemmieJson $desiredPath @{sharing=$false}
        Close-RemmieWindow
        Stop-RemmieServices
        foreach($name in $services){& sc.exe delete $name | Out-Null;NativeCheck}
        foreach($name in @('RemmieHost-HTTPS','RemmieHost-WebRTC','RemmieHost-LocalRelay-HTTPS','RemmieHost-Tailscale-HTTPS','RemmieHost-Tailscale-WebRTC','RemmieHost-Tailscale-RelayHTTPS')){Remove-NetFirewallRule -Name $name -ErrorAction SilentlyContinue}
        Set-Shortcut $startLink $false;Set-Shortcut $desktopLink $false
        $receipt=Read-JsonOrNull (Join-Path $installRoot 'installation.json')
        if($receipt){foreach($backup in @($receipt.backups)){if(Test-Path -LiteralPath $backup){Remove-RecognizedDirectory $backup $env:ProgramFiles 'RemmieHost.previous-'}}}
        Remove-RecognizedDirectory $installRoot $env:ProgramFiles 'RemmieHost'
        $updateRoot=Get-RemmieChildPath $env:ProgramFiles 'RemmieHostUpdates'
        $updateMarker=Join-Path $updateRoot 'owner.marker'
        if((Test-Path -LiteralPath $updateMarker) -and (Get-Content -LiteralPath $updateMarker -Raw).Trim() -eq 'RemmieHostUpdater-v1'){
            Remove-Item -LiteralPath $updateRoot -Recurse -Force
        }
        Remove-Item -LiteralPath $uninstallKey -ErrorAction SilentlyContinue
        if($RemoveLocalSettings -and (Test-Path -LiteralPath $dataRoot)){
            Assert-Targets
            Remove-Item -LiteralPath $dataRoot -Recurse -Force
        }
        Report @{phase='uninstalled';settingsRetained=(-not $RemoveLocalSettings)}
        exit 0
    }
    Write-Output 'Verifying the bundled application and runtime...'
    $manifest=Test-RemmieBundle $Bundle
    if(-not (Test-Path -LiteralPath (Join-Path $Bundle 'Uninstall.exe'))){throw 'The setup-generated uninstaller is missing.'}
    $release=Read-JsonOrNull (Join-Path $Bundle 'release.json')
    if($release.version -notmatch '^\d+\.\d+\.\d+$'){throw 'Invalid package version.'}
    $oldRelease=if($existing){Read-JsonOrNull (Join-Path $installRoot 'release.json')}else{$null}
    if($oldRelease -and [version]$oldRelease.version -gt [version]$release.version){throw 'A newer Remmie version is installed; downgrade is refused.'}
    $owner=if($oldConfig){$oldConfig.owner_sid}else{[RemmieReleaseNative]::InteractiveOwner()}
    $localAddress=Get-LocalAddress
    $wasDesired=$false;$oldBoot=$true;$oldReady=$false;$oldInstance=$null
    if($existing){
        $intent=Read-JsonOrNull $desiredPath;$wasDesired=$intent -and $intent.sharing -eq $true
        $oldBoot=(Get-CimInstance Win32_Service -Filter "Name='RemmieDesktopBroker'").StartMode -eq 'Auto'
        $status=Read-JsonOrNull (Join-Path $dataRoot 'recovery.local\status.local.json')
        if($status){$oldReady=$status.ready -eq $true;$oldInstance=$status.instance}
    }
    $enableBoot=if($Boot -eq 'Keep'){$oldBoot}else{$Boot -eq 'Enabled'}
    $nonce=[Guid]::NewGuid().ToString('N')
    $stage=Join-Path $env:ProgramFiles ('RemmieHost.staging-'+$nonce)
    $backup=Join-Path $env:ProgramFiles ('RemmieHost.previous-'+$nonce)
    [void][IO.Directory]::CreateDirectory($stage)
    Grant-InstallAccess $stage $owner
    Write-Output ('Preparing '+$manifest.files.Count+' application files...')
    $copied=0
    foreach($entry in $manifest.files){
        $destination=Get-RemmieChildPath $stage $entry.path
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination))
        Copy-Item -LiteralPath (Get-RemmieChildPath $Bundle $entry.path) -Destination $destination
        $copied++
        if($copied % 500 -eq 0){Write-Output ('Prepared '+$copied+' of '+$manifest.files.Count+' files.')}
    }
    Copy-Item -LiteralPath (Join-Path $Bundle 'bundle-manifest.json'),(Join-Path $Bundle 'Uninstall.exe') -Destination $stage
    Write-Output 'Checking staged files and runtime dependencies...'
    [void](Test-RemmieBundle $stage)
    & (Join-Path $stage 'runtime\python.exe') -I -B (Join-Path $stage 'installer\Probe-Runtime.py')
    NativeCheck
    $previousReceipt=if($existing){Read-JsonOrNull (Join-Path $installRoot 'installation.json')}else{$null}
    $oldRegistry=if($existing){Get-ItemProperty -LiteralPath $uninstallKey -ErrorAction SilentlyContinue}else{$null}
    $oldDesktop=Test-Path -LiteralPath $desktopLink
    $backups=@();if($previousReceipt){$backups+=@($previousReceipt.backups)};if($existing){$backups+=$backup}
    Write-RemmieJson (Join-Path $stage 'service.json') @{format=1;owner_sid=$owner}
    Write-RemmieJson (Join-Path $stage 'installation.json') @{format=1;version=$release.version;installedAt=[DateTime]::UtcNow.ToString('o');backups=$backups}
    [void][IO.Directory]::CreateDirectory($dataRoot)
    Write-RemmieJson $desiredPath @{sharing=$false}
    if($existing){
        Write-Output 'Closing Remmie Host and stopping its services for replacement...'
        try{Close-RemmieWindow;Stop-RemmieServices}
        catch{Write-RemmieJson $desiredPath @{sharing=[bool]$wasDesired};Start-Service -Name RemmieDesktopBroker -ErrorAction SilentlyContinue;throw}
    }
    $finalize={
        Write-Output 'Restoring services, network rules and saved sharing choice...'
        Configure-Services $owner $enableBoot
        Set-Firewall $localAddress
        Start-Service -Name RemmieDesktopBroker
        (Get-Service -Name RemmieDesktopBroker).WaitForStatus([ServiceProcess.ServiceControllerStatus]::Running,[TimeSpan]::FromSeconds(20))
        Write-RemmieJson $desiredPath @{sharing=[bool]$wasDesired}
        if($wasDesired -and $oldReady){
            $deadline=[DateTime]::UtcNow.AddSeconds(150)
            do{
                Start-Sleep -Milliseconds 500
                $status=Read-JsonOrNull (Join-Path $dataRoot 'recovery.local\status.local.json')
                $ready=$status -and $status.ready -eq $true -and $status.phase -eq 'running' -and $status.instance -ne $oldInstance
            }while(-not $ready -and [DateTime]::UtcNow -lt $deadline)
            if(-not $ready){throw 'Updated host did not return ready; restoring the previous version.'}
        }
        Register-App $release
        Set-Shortcut $startLink $true;Set-Shortcut $desktopLink ([bool]$DesktopShortcut)
    }
    $restore={param($phase)
        Write-Output ('Restoring the previous installation: '+$phase+'...')
        if($phase -eq 'before'){Write-RemmieJson $desiredPath @{sharing=$false};Stop-RemmieServices}
        elseif($existing){
            Configure-Services $owner $oldBoot;Set-Firewall $localAddress
            if($oldRegistry){
                if(Test-Path -LiteralPath $uninstallKey){Remove-Item -LiteralPath $uninstallKey}
                New-Item -Path $uninstallKey -Force | Out-Null
                foreach($property in $oldRegistry.PSObject.Properties | Where-Object {$_.MemberType -eq 'NoteProperty' -and $_.Name -notlike 'PS*'}){
                    $kind=if($property.Value -is [int]){'DWord'}else{'String'}
                    New-ItemProperty -Path $uninstallKey -Name $property.Name -Value $property.Value -PropertyType $kind -Force | Out-Null
                }
            }
            Set-Shortcut $startLink $true;Set-Shortcut $desktopLink $oldDesktop
            Write-RemmieJson $desiredPath @{sharing=[bool]$wasDesired};Start-Service -Name RemmieDesktopBroker
        }
        else{
            foreach($name in $services){if(Get-Service -Name $name -ErrorAction SilentlyContinue){& sc.exe delete $name | Out-Null}}
            foreach($name in @('RemmieHost-HTTPS','RemmieHost-WebRTC','RemmieHost-LocalRelay-HTTPS','RemmieHost-Tailscale-HTTPS','RemmieHost-Tailscale-WebRTC','RemmieHost-Tailscale-RelayHTTPS')){Remove-NetFirewallRule -Name $name -ErrorAction SilentlyContinue}
            Set-Shortcut $startLink $false;Set-Shortcut $desktopLink $false
            Remove-Item -LiteralPath $uninstallKey -ErrorAction SilentlyContinue
        }
    }
    $replacementMode=''
    Write-Output 'Installing the verified application files...'
    try{Invoke-RemmieDirectorySwap $installRoot $stage $backup $finalize $restore ([ref]$replacementMode)}
    catch{if($existing){Write-RemmieJson $desiredPath @{sharing=[bool]$wasDesired}};throw}
    Write-Output ('Remmie Host '+$release.version+' installed successfully.')
    Report @{phase='installed';version=$release.version;upgrade=[bool]$existing;sharingRestored=[bool]$wasDesired;bootEnabled=[bool]$enableBoot;localAddress=$localAddress;fileReplacement=$replacementMode}
} catch {
    $detail=$_.Exception.Message
    if($stage -and (Test-Path -LiteralPath $stage)){
        try{
            $checked=Get-RemmieChildPath $env:ProgramFiles ([IO.Path]::GetFileName($stage))
            if($checked -ne $stage -or -not [IO.Path]::GetFileName($checked).StartsWith('RemmieHost.staging-',[StringComparison]::OrdinalIgnoreCase)){throw 'Unexpected temporary cleanup target.'}
            Remove-Item -LiteralPath $checked -Recurse -Force
        }catch{$detail+='; temporary cleanup also reported: '+$_.Exception.Message}
    }
    Report @{phase='failed';detail=$detail;location=$_.ScriptStackTrace}
    exit 1
} finally {
    if($ownsInstallerLock){$installerLock.ReleaseMutex()}
    if($installerLock){$installerLock.Dispose()}
}

param([Parameter(Mandatory=$true)][string]$Bundle, [Parameter(Mandatory=$true)][string]$OwnerSid, [Parameter(Mandatory=$true)][string]$LocalAddress, [Parameter(Mandatory=$true)][string]$ResultFile)
$ErrorActionPreference = 'Stop'
$installRoot = [IO.Path]::GetFullPath((Join-Path $env:ProgramFiles 'RemmieHost'))
$dataRoot = [IO.Path]::GetFullPath((Join-Path $env:ProgramData 'RemmieHost'))
function Report($phase, $detail = '') { [ordered]@{ phase=$phase; detail=$detail } | ConvertTo-Json | Set-Content -LiteralPath $ResultFile -Encoding utf8 }
function NativeCheck { if ($LASTEXITCODE -ne 0) { throw "System command failed with exit code $LASTEXITCODE" } }
try {
    if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator approval is required for service installation.' }
    if (-not $installRoot.StartsWith(([IO.Path]::GetFullPath($env:ProgramFiles) + '\'),[StringComparison]::OrdinalIgnoreCase)) { throw 'Unexpected install path.' }
    if (-not $dataRoot.StartsWith(([IO.Path]::GetFullPath($env:ProgramData) + '\'),[StringComparison]::OrdinalIgnoreCase)) { throw 'Unexpected state path.' }
    $bundleRoot = (Resolve-Path -LiteralPath $Bundle).Path
    $manifest = Get-Content -LiteralPath (Join-Path $bundleRoot 'bundle-manifest.json') -Raw | ConvertFrom-Json
    Report 'verifying'
    foreach ($entry in $manifest.files) {
        $target = [IO.Path]::GetFullPath((Join-Path $bundleRoot $entry.path))
        if (-not $target.StartsWith(($bundleRoot + '\'),[StringComparison]::OrdinalIgnoreCase)) { throw 'Bundle path escapes the package.' }
        if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $entry.sha256) { throw "Bundle integrity mismatch: $($entry.path)" }
    }
    if(Test-Path -LiteralPath $installRoot){
        if(-not (Test-Path -LiteralPath (Join-Path $installRoot 'installed.marker'))){throw 'Unrecognized existing installation directory.'}
        foreach($entry in $manifest.files){if((Get-FileHash -LiteralPath (Join-Path $installRoot $entry.path) -Algorithm SHA256).Hash -ne $entry.sha256){throw 'Existing installation differs from this package; refusing an unchecked repair.'}}
        if(Get-Service -Name RemmieDesktopBroker,RemmieTransport -ErrorAction SilentlyContinue | Where-Object {$_.Status -ne 'Stopped'}){throw 'Stop the installed services before resuming setup.'}
    }else{
        New-Item -ItemType Directory -Path $installRoot | Out-Null
        & icacls.exe $installRoot '/inheritance:r' '/grant:r' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null; NativeCheck
        Report 'copying'
        Get-ChildItem -LiteralPath $bundleRoot -Force | Copy-Item -Destination $installRoot -Recurse
    }
    New-Item -ItemType Directory -Path $dataRoot -Force | Out-Null
    [ordered]@{ owner_sid=$OwnerSid; format=1 } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $installRoot 'service.json') -Encoding utf8
    $binary = '"' + (Join-Path $installRoot 'RemmieServices.exe') + '"'
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class RemmieServiceSetup {
 [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern IntPtr OpenSCManager(string m,string d,uint a);
 [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern IntPtr CreateService(IntPtr manager,string name,string display,uint access,uint type,uint start,uint error,string binary,string group,IntPtr tag,string dependencies,string account,string password);
 [DllImport("advapi32.dll")] static extern bool CloseServiceHandle(IntPtr handle);
 public static void Create(string name,string display,string binary,string account,uint start) {
  if(name!="RemmieTransport"&&name!="RemmieDesktopBroker")throw new ArgumentException();
  if(String.IsNullOrEmpty(account))account=null;
  IntPtr manager=OpenSCManager(null,null,3);if(manager==IntPtr.Zero)throw new System.ComponentModel.Win32Exception();
  try{IntPtr service=CreateService(manager,name,display,0xF01FF,0x10,start,1,binary,null,IntPtr.Zero,null,account,null);if(service==IntPtr.Zero)throw new System.ComponentModel.Win32Exception();CloseServiceHandle(service);}finally{CloseServiceHandle(manager);}
 }
}
'@
    if(-not (Get-Service -Name RemmieTransport -ErrorAction SilentlyContinue)){[RemmieServiceSetup]::Create('RemmieTransport','Remmie transport before sign-in',"$binary --transport",'NT SERVICE\RemmieTransport',3)}
    if(-not (Get-Service -Name RemmieDesktopBroker -ErrorAction SilentlyContinue)){[RemmieServiceSetup]::Create('RemmieDesktopBroker','Remmie desktop broker',$binary,$null,2)}
    $descriptor=(& sc.exe sdshow RemmieDesktopBroker | Where-Object { $_ -like 'D:*' }) -join ''
    if(-not $descriptor){throw 'Could not read broker service permissions.'}
    $ace='(A;;LCRPLORC;;;'+$OwnerSid+')'
    if($descriptor.Contains('S:')){$descriptor=$descriptor.Insert($descriptor.IndexOf('S:'),$ace)}else{$descriptor+=$ace}
    & sc.exe sdset RemmieDesktopBroker $descriptor | Out-Null; NativeCheck
    $transportSid = ([Security.Principal.NTAccount]'NT SERVICE\RemmieTransport').Translate([Security.Principal.SecurityIdentifier]).Value
    & icacls.exe $installRoot '/grant' "*$($transportSid):(OI)(CI)RX" | Out-Null; NativeCheck
    & icacls.exe $dataRoot '/inheritance:r' '/grant:r' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' "*$($OwnerSid):(OI)(CI)M" "*$($transportSid):(OI)(CI)M" | Out-Null; NativeCheck
    & sc.exe failure RemmieDesktopBroker reset= 86400 actions= restart/20000/restart/20000/restart/60000 | Out-Null; NativeCheck
    & sc.exe failureflag RemmieDesktopBroker 1 | Out-Null; NativeCheck
    New-NetFirewallRule -Name 'RemmieHost-HTTPS' -DisplayName 'Remmie Host HTTPS' -Direction Inbound -Action Allow -Program (Join-Path $installRoot 'caddy.exe') -Protocol TCP -LocalPort 443 -LocalAddress $LocalAddress -Profile Any | Out-Null
    New-NetFirewallRule -Name 'RemmieHost-WebRTC' -DisplayName 'Remmie Host WebRTC UDP' -Direction Inbound -Action Allow -Program (Join-Path $installRoot 'runtime\python.exe') -Protocol UDP -LocalPort '1024-65535' -LocalAddress $LocalAddress -Profile Any | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $dataRoot 'app.local') -Force | Out-Null
    @{sharing=$false} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $dataRoot 'app.local\desired.local.json') -Encoding utf8
    Report 'starting-idle-service'
    Start-Service -Name RemmieDesktopBroker
    $uninstallKey='HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\RemmieHost'
    New-Item -Path $uninstallKey -Force | Out-Null
    New-ItemProperty -Path $uninstallKey -Name DisplayName -Value 'Remmie Host' -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $uninstallKey -Name DisplayVersion -Value '0.2.0' -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $uninstallKey -Name InstallLocation -Value $installRoot -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $uninstallKey -Name UninstallString -Value ('powershell.exe -NoProfile -ExecutionPolicy Bypass -File "'+(Join-Path $installRoot 'Uninstall-App.ps1')+'"') -PropertyType String -Force | Out-Null
    Report 'installed'
} catch { Report 'failed' $_.Exception.Message; throw }

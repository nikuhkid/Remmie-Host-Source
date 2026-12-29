$ErrorActionPreference='Stop'
if($env:USERNAME -ne 'WDAGUtilityAccount' -or -not (Test-Path C:\RemmieTests\sandbox-only.marker)){throw 'Owned guest only'}
. "$PSScriptRoot\..\installer\Install.Core.ps1"
Add-Type @'
using System;using System.Runtime.InteropServices;using Microsoft.Win32.SafeHandles;
public static class RemmieDirectoryLock {
 [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
 public static extern SafeFileHandle CreateFile(string name,uint access,uint sharing,IntPtr security,uint disposition,uint flags,IntPtr template);
}
'@
$base=Join-Path $env:TEMP ('RemmieSwap-'+[Guid]::NewGuid().ToString('N'));[void][IO.Directory]::CreateDirectory($base)
$results=New-Object 'Collections.Generic.List[object]'
function Check([bool]$value,[string]$name){if(-not $value){throw $name};$results.Add(@{name=$name;passed=$true})}
try{
    foreach($scenario in @('commit','finalize-failure','locked-child')){
        $area=Join-Path $base $scenario;[void][IO.Directory]::CreateDirectory($area)
        $root=Join-Path $area 'RemmieHost';$stage=$root+'.staging';$backup=$root+'.previous'
        foreach($path in @($root,$stage)){[void][IO.Directory]::CreateDirectory($path)}
        [IO.File]::WriteAllText((Join-Path $root 'aaa'),'old-extra');[IO.File]::WriteAllText((Join-Path $root 'identity'),'old')
        [IO.File]::WriteAllText((Join-Path $stage 'identity'),'new')
        $handle=[RemmieDirectoryLock]::CreateFile($root,1,3,[IntPtr]::Zero,3,0x02000000,[IntPtr]::Zero)
        if($handle.IsInvalid){throw 'Could not create the real Win32 directory lock fixture'}
        $file=$null;$phases=New-Object 'Collections.Generic.List[string]'
        try{
            if($scenario -eq 'locked-child'){$file=[IO.File]::Open((Join-Path $root 'identity'),[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::None)}
            $failed=$false
            $replacement=''
            try{Invoke-RemmieDirectorySwap $root $stage $backup {if($scenario -eq 'finalize-failure'){throw 'owned-finalize-failure'}} {param($phase)$phases.Add($phase)} ([ref]$replacement)}catch{$failed=$true;$failure=$_.Exception.Message}
            if($scenario -eq 'commit'){
                Check (-not $failed) 'root-only Win32 lock permits transactional content replacement'
                Check ((Get-Content (Join-Path $root 'identity')) -eq 'new' -and (Get-Content (Join-Path $backup 'identity')) -eq 'old') 'locked-root commit preserves the original backup'
                Check ($replacement -eq 'directory-contents') ('actual sharing violation selects compatibility replacement: '+$replacement)
            }else{
                Check $failed ($scenario+' is reported instead of bypassing a file lock')
                if($file){$file.Dispose();$file=$null}
                Check ((Get-Content (Join-Path $root 'identity')) -eq 'old' -and (Get-Content (Join-Path $root 'aaa')) -eq 'old-extra') ($scenario+' restores every moved original entry')
                Check ((Get-Content (Join-Path $stage 'identity')) -eq 'new') ($scenario+' retains the candidate separately')
                Check ($phases.Count -eq 2) ($scenario+' executes both rollback phases')
            }
        }finally{if($file){$file.Dispose()};$handle.Dispose()}
    }
    @{passed=$true;checks=$results.ToArray();guestOnly=$true} | ConvertTo-Json -Depth 6 | Set-Content C:\RemmieTests\locked-root-tests.json
}finally{
    $resolved=[IO.Path]::GetFullPath($base);$tempRoot=[IO.Path]::GetFullPath($env:TEMP).TrimEnd('\')+'\'
    if(-not $resolved.StartsWith($tempRoot,[StringComparison]::OrdinalIgnoreCase) -or -not [IO.Path]::GetFileName($resolved).StartsWith('RemmieSwap-')){throw 'Unexpected guest test cleanup path'}
    Remove-Item -LiteralPath $resolved -Recurse -Force
}

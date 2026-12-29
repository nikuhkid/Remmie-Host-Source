param([Parameter(Mandatory=$true)][string]$RequestFile,[switch]$Quiet)
$ErrorActionPreference='Stop'
$env:PSModulePath="$env:WINDIR\System32\WindowsPowerShell\v1.0\Modules;$env:ProgramFiles\WindowsPowerShell\Modules"
$root=Join-Path $env:ProgramFiles 'RemmieHost'
if([IO.Path]::GetFullPath($PSScriptRoot) -ne (Join-Path $root 'installer')){throw 'The update helper must run from the protected installation'}
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
if(-not ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)){throw 'Windows administrator approval is required'}
. (Join-Path $root 'installer\Install.Core.ps1')
$owned=Get-RemmieChildPath $env:ProgramFiles 'RemmieHostUpdates'
try {
    $marker=Join-Path $owned 'owner.marker'
    if((Test-Path -LiteralPath $owned) -and (-not (Test-Path -LiteralPath $marker) -or (Get-Content -LiteralPath $marker -Raw).Trim() -ne 'RemmieHostUpdater-v1')){throw 'The update staging directory is not owned by Remmie'}
    [void][IO.Directory]::CreateDirectory($owned)
    $acl=New-Object Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true,$false)
    $administrators=New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544')
    $system=New-Object Security.Principal.SecurityIdentifier('S-1-5-18')
    $acl.SetOwner($administrators)
    foreach($principal in @($administrators,$system)){
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($principal,'FullControl','ContainerInherit,ObjectInherit','None','Allow')))
    }
    Set-Acl -LiteralPath $owned -AclObject $acl
    [IO.File]::WriteAllText($marker,'RemmieHostUpdater-v1')
    $stage=Get-RemmieChildPath $owned ([Guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($stage)
    $python=Join-Path $root 'runtime\python.exe'
    $output=@(& $python -B (Join-Path $root 'remmie\updates.py') --prepare-install $RequestFile --staging $stage)
    if($LASTEXITCODE -ne 0 -or $output.Count -ne 1){throw 'The elevated package verification failed'}
    $package=[IO.Path]::GetFullPath([string]$output[0])
    if([IO.Path]::GetDirectoryName($package) -ne $stage -or [IO.Path]::GetFileName($package) -notmatch '^Remmie-Host-\d+\.\d+\.\d+-windows-x64-setup\.exe$'){throw 'Unexpected staged installer path'}
    # Do not keep a working-directory handle in the installation being replaced.
    Set-Location -LiteralPath $owned
    [Environment]::CurrentDirectory=$owned
    $process=Start-Process -FilePath $package -ArgumentList '/S' -Wait -PassThru
    @{exitCode=$process.ExitCode;finished=[DateTime]::UtcNow.ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $stage 'result.json') -Encoding utf8
    if($process.ExitCode -notin @(0,3010)){throw ('Setup did not complete successfully (exit '+$process.ExitCode+').')}
    # This exact administrator-protected file is no longer running. Keep only
    # its tiny receipt; the original user cache remains available for diagnosis.
    Remove-Item -LiteralPath $package -Force
} catch {
    if($Quiet){[Console]::Error.WriteLine('Update not installed: '+$_.Exception.Message)}
    else{
        Add-Type -AssemblyName System.Windows.Forms
        [void][System.Windows.Forms.MessageBox]::Show(('Update not installed: '+$_.Exception.Message),'Remmie update')
    }
    exit 1
}

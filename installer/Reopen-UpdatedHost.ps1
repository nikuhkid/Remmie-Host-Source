$ErrorActionPreference='Stop'
$root=Join-Path $env:ProgramFiles 'RemmieHost'
if([IO.Path]::GetFullPath($PSScriptRoot) -ne (Join-Path $root 'installer')){throw 'Run the installed reopen helper only'}
. (Join-Path $PSScriptRoot 'Install.Core.ps1')
$receipt=Join-Path $env:ProgramData 'RemmieHost\update-reopen.local.json'
try{
    $launcher=Join-Path $root 'Remmie Host.exe'
    $process=Start-Process -FilePath $launcher -ArgumentList '--reopen-after-update' -WindowStyle Hidden -PassThru
    $handle=$process.Handle
    if(-not $process.WaitForExit(30000) -or $process.ExitCode -ne 0){throw 'The normal-user application launcher could not start'}
    $deadline=[DateTime]::UtcNow.AddSeconds(30)
    do{
        $gui=@(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object {$_.ExecutablePath -eq (Join-Path $root 'runtime\pythonw.exe') -and $_.CommandLine -like '*-m remmie.host_app --updated*'})
        foreach($entry in $gui){
            $window=Get-Process -Id $entry.ProcessId -ErrorAction SilentlyContinue
            if($window -and $window.MainWindowHandle -ne 0){
                Write-RemmieJson $receipt @{phase='reopened';version=(Get-Content (Join-Path $root 'VERSION') -Raw).Trim();pid=$entry.ProcessId;finished=[DateTime]::UtcNow.ToString('o')}
                Write-Output 'Remmie Host reopened in your normal Windows account.'
                exit 0
            }
        }
        Start-Sleep -Milliseconds 250
    }while([DateTime]::UtcNow -lt $deadline)
    throw 'The updated host window did not appear'
}catch{
    Write-RemmieJson $receipt @{phase='reopen-failed';detail=$_.Exception.Message;finished=[DateTime]::UtcNow.ToString('o')}
    Write-Output ('The update is installed, but Remmie Host could not reopen automatically. Open it from Start. '+$_.Exception.Message)
    exit 1
}

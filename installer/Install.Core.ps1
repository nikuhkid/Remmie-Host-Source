$ErrorActionPreference='Stop'

function Get-RemmieChildPath([string]$Root,[string]$Relative) {
    $rootPath=[IO.Path]::GetFullPath($Root).TrimEnd('\')
    if([string]::IsNullOrWhiteSpace($Relative) -or [IO.Path]::IsPathRooted($Relative) -or $Relative.Contains(':')){throw 'Invalid package path.'}
    if(($Relative -split '[\\/]') -contains '..'){throw 'Package path traversal rejected.'}
    $path=[IO.Path]::GetFullPath((Join-Path $rootPath $Relative))
    if(-not $path.StartsWith($rootPath+'\',[StringComparison]::OrdinalIgnoreCase)){throw 'Package path escapes its root.'}
    $parent=$path
    while($parent -and $parent.Length -ge $rootPath.Length){
        if((Test-Path -LiteralPath $parent) -and ((Get-Item -LiteralPath $parent -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)){throw 'Reparse points are not supported in installation paths.'}
        $parent=[IO.Path]::GetDirectoryName($parent)
    }
    return $path
}

function Test-RemmieBundle([string]$Root) {
    $manifest=Get-Content -LiteralPath (Join-Path $Root 'bundle-manifest.json') -Raw | ConvertFrom-Json
    if($manifest.format -ne 1 -or @($manifest.files).Count -lt 1){throw 'Unsupported or empty bundle manifest.'}
    $seen=New-Object 'Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    foreach($entry in $manifest.files){
        $path=Get-RemmieChildPath $Root $entry.path
        if(-not $seen.Add($path)){throw 'Duplicate package path.'}
        if(-not (Test-Path -LiteralPath $path -PathType Leaf)){throw ('Missing package file: '+$entry.path)}
        if((Get-Item -LiteralPath $path).Length -ne $entry.bytes -or (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $entry.sha256){throw ('Package integrity mismatch: '+$entry.path)}
    }
    foreach($required in @('Remmie Host.exe','RemmieServices.exe','runtime\python.exe','runtime\pythonw.exe','caddy.exe','remmie-relay.exe','runtime-update.json','installed.marker','release.json','installer\Manage-Install.ps1','installer\Install.Core.ps1')){
        if(-not $seen.Contains((Get-RemmieChildPath $Root $required))){throw ('Required package file missing: '+$required)}
    }
    return $manifest
}

function Write-RemmieJson([string]$Path,$Value) {
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Path))
    $temporary=$Path+'.'+[Guid]::NewGuid().ToString('N')+'.tmp'
    [IO.File]::WriteAllText($temporary,($Value | ConvertTo-Json -Depth 15),[Text.UTF8Encoding]::new($false))
    if([IO.File]::Exists($Path)){[IO.File]::Replace($temporary,$Path,[NullString]::Value)}else{[IO.File]::Move($temporary,$Path)}
}

function Invoke-RemmieDirectorySwap([string]$Root,[string]$Stage,[string]$Backup,[scriptblock]$Finalize,[scriptblock]$Restore,$Mode=$null) {
    if($null -ne $Mode -and $Mode -isnot [ref]){throw 'Replacement mode must be an output reference.'}
    $parent=[IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($Root))
    foreach($candidate in @($Stage,$Backup)){
        if([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($candidate)) -ne $parent){throw 'Transaction directories must share the installation parent.'}
        if(-not ([IO.Path]::GetFileName($candidate).StartsWith([IO.Path]::GetFileName($Root)+'.',[StringComparison]::OrdinalIgnoreCase))){throw 'Unexpected transaction directory.'}
    }
    if(Test-Path -LiteralPath $Backup){throw 'Transaction backup already exists.'}
    $hadPrevious=Test-Path -LiteralPath $Root
    $swapped=$false;$contentsSwap=$false
    $oldMoved=New-Object 'Collections.Generic.List[string]'
    $newMoved=New-Object 'Collections.Generic.List[string]'
    if($Mode){$Mode.Value='directory'}
    try {
        if($hadPrevious){
            try{Move-Item -LiteralPath $Root -Destination $Backup -ErrorAction Stop}
            catch [IO.IOException],[UnauthorizedAccessException]{
                # The original 0.9 updater can retain a Win32 current-directory
                # handle to Root. Preserve that directory and transact its
                # children instead; never bypass a lock on an individual file.
                if(-not (Test-Path -LiteralPath $Root -PathType Container) -or (Test-Path -LiteralPath $Backup)){throw}
                $oldEntries=@(Get-ChildItem -LiteralPath $Root -Force | Sort-Object Name)
                foreach($entry in $oldEntries){[void](Get-RemmieChildPath $Root $entry.Name)}
                $contentsSwap=$true;if($Mode){$Mode.Value='directory-contents'}
                [void][IO.Directory]::CreateDirectory($Backup)
                foreach($entry in $oldEntries){
                    Move-Item -LiteralPath $entry.FullName -Destination (Join-Path $Backup $entry.Name) -ErrorAction Stop
                    $oldMoved.Add($entry.Name)
                }
            }
        }
        if($contentsSwap){
            foreach($entry in @(Get-ChildItem -LiteralPath $Stage -Force | Sort-Object Name)){
                [void](Get-RemmieChildPath $Stage $entry.Name)
                Move-Item -LiteralPath $entry.FullName -Destination (Join-Path $Root $entry.Name) -ErrorAction Stop
                $newMoved.Add($entry.Name)
            }
        }else{Move-Item -LiteralPath $Stage -Destination $Root -ErrorAction Stop}
        $swapped=$true
        & $Finalize
        if($contentsSwap){[IO.Directory]::Delete($Stage)}
    } catch {
        $failure=$_
        $recoveryFailure=$null
        try{& $Restore 'before'}catch{$recoveryFailure=$_}
        try{
            if($contentsSwap){
                [void][IO.Directory]::CreateDirectory($Stage)
                foreach($name in $newMoved){Move-Item -LiteralPath (Join-Path $Root $name) -Destination (Join-Path $Stage $name) -ErrorAction Stop}
                foreach($name in $oldMoved){Move-Item -LiteralPath (Join-Path $Backup $name) -Destination (Join-Path $Root $name) -ErrorAction Stop}
                if(Test-Path -LiteralPath $Backup){[IO.Directory]::Delete($Backup)}
            }else{
                if($swapped -and (Test-Path -LiteralPath $Root)){Move-Item -LiteralPath $Root -Destination $Stage -ErrorAction Stop}
                if($hadPrevious -and (Test-Path -LiteralPath $Backup)){Move-Item -LiteralPath $Backup -Destination $Root -ErrorAction Stop}
            }
        }catch{$recoveryFailure=$_}
        try{& $Restore 'after'}catch{$recoveryFailure=$_}
        if($recoveryFailure){throw ('Setup failed: '+$failure.Exception.Message+'; recovery also reported: '+$recoveryFailure.Exception.Message)}
        throw $failure
    }
}

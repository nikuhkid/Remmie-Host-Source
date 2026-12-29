param([Parameter(Mandatory=$true)][string]$WorkRoot,[string]$FixtureProfile)
$ErrorActionPreference='Stop'
$workRoot=[IO.Path]::GetFullPath($WorkRoot).TrimEnd('\')+'\'
if($FixtureProfile){
    $FixtureProfile=[IO.Path]::GetFullPath($FixtureProfile)
    if(-not $FixtureProfile.StartsWith($workRoot,[StringComparison]::OrdinalIgnoreCase) -or (Split-Path -Leaf $FixtureProfile) -ne 'browser' -or -not (Split-Path -Leaf (Split-Path -Parent $FixtureProfile)).StartsWith('remmie-')){throw 'Refusing browser cleanup outside an owned fixture profile'}
}
function Get-OwnedRoots {
    $rows=@()
    Get-CimInstance Win32_Process -Filter "name='msedge.exe'"|ForEach-Object {
        $line=$_.CommandLine
        if($line -notlike '*--headless*' -or $line -match '(?:^|\s)--type='){return}
        $match=[regex]::Match($line,'--user-data-dir=(?:"([^"]+)"|([^ ]+))')
        if(-not $match.Success){return}
        $directory=[IO.Path]::GetFullPath($match.Groups[1].Value+$match.Groups[2].Value)
        $parent=Split-Path -Leaf (Split-Path -Parent $directory)
        if($directory.StartsWith($workRoot,[StringComparison]::OrdinalIgnoreCase) -and (Split-Path -Leaf $directory) -eq 'browser' -and $parent.StartsWith('remmie-') -and (-not $FixtureProfile -or $directory -eq $FixtureProfile)){
            $rows += [pscustomobject]@{PID=$_.ProcessId;Created=$_.CreationDate;Profile=$directory;Fixture=$parent;CommandLine=$line}
        }
    }
    return $rows
}
$roots=@(Get-OwnedRoots)
$stopped=@()
foreach($entry in $roots){
    $current=Get-CimInstance Win32_Process -Filter "ProcessId=$($entry.PID)"
    if($current -and $current.CreationDate -eq $entry.Created -and $current.CommandLine -eq $entry.CommandLine){
        Stop-Process -Id $entry.PID -ErrorAction Stop
        $stopped += [pscustomobject]@{PID=$entry.PID;Fixture=$entry.Fixture}
    }
}
Start-Sleep -Milliseconds 400
$remaining=@(Get-OwnedRoots)
if($remaining.Count){throw 'An owned browser root remains after cleanup'}
[pscustomobject]@{stoppedCount=$stopped.Count;remainingOwnedRoots=$remaining.Count;stopped=$stopped;scope='Only headless Remmie fixture roots under this work directory; no profile files deleted'}|ConvertTo-Json -Depth 4 -Compress

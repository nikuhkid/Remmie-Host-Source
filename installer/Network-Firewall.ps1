param(
    [Parameter(Mandatory=$true)][ValidateSet('apply','restore')][string]$Action,
    [Parameter(Mandatory=$true)][string]$NodeAddress,
    [Parameter(Mandatory=$true)][string]$Root,
    [Parameter(Mandatory=$true)][string]$Snapshot
)
$ErrorActionPreference='Stop'
$ip=[Net.IPAddress]::Parse($NodeAddress)
$bytes=$ip.GetAddressBytes()
if($bytes.Length -ne 4 -or $bytes[0] -ne 100 -or $bytes[1] -lt 64 -or $bytes[1] -gt 127){throw 'Expected this node''s Tailscale IPv4 address.'}
$installed=[IO.Path]::GetFullPath((Join-Path $env:ProgramFiles 'RemmieHost'))
if([IO.Path]::GetFullPath($Root) -ne $installed){throw 'Unexpected installed program root.'}
$protected=[IO.Path]::GetFullPath((Join-Path $env:ProgramData 'RemmieHost\app.local\update-backups.local'))+'\'
if(-not [IO.Path]::GetFullPath($Snapshot).StartsWith($protected,[StringComparison]::OrdinalIgnoreCase)){throw 'Firewall backup must stay in restricted Remmie storage.'}
$expected=@(
    @{name='RemmieHost-Tailscale-HTTPS';display='Remmie Host Tailscale HTTPS';program=(Join-Path $installed 'caddy.exe');protocol='TCP';port='443'},
    @{name='RemmieHost-Tailscale-WebRTC';display='Remmie Host Tailscale WebRTC UDP';program=(Join-Path $installed 'runtime\python.exe');protocol='UDP';port='1024-65535'}
)
function Remove-OwnedRules {
    foreach($spec in $expected){
        $rule=Get-NetFirewallRule -Name $spec.name -ErrorAction SilentlyContinue
        if($rule){
            $app=$rule | Get-NetFirewallApplicationFilter
            $port=$rule | Get-NetFirewallPortFilter
            $address=$rule | Get-NetFirewallAddressFilter
            $privateSources=@($address.RemoteAddress)
            if($app.Program -ne $spec.program -or [string]$port.Protocol -ne $spec.protocol -or [string]$port.LocalPort -ne $spec.port -or [string]$address.LocalAddress -ne $NodeAddress -or $privateSources.Count -ne 1 -or $privateSources[0] -notin @('100.64.0.0/10','100.64.0.0/255.192.0.0')){throw 'Tailscale rule ownership or address scope changed; refusing to remove it.'}
            Remove-NetFirewallRule -Name $spec.name
        }
    }
}
if($Action -eq 'apply'){
    if(Test-Path -LiteralPath $Snapshot){throw 'Refusing to overwrite an existing firewall receipt.'}
    foreach($spec in $expected){if(Get-NetFirewallRule -Name $spec.name -ErrorAction SilentlyContinue){throw 'Tailscale rule name already exists; existing rules were left unchanged.'}}
    New-Item -ItemType Directory -Path ([IO.Path]::GetDirectoryName($Snapshot)) -Force | Out-Null
    @{format=1;address=$NodeAddress;rules=@($expected | ForEach-Object {$_.name})} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $Snapshot -Encoding utf8
    try{
        foreach($spec in $expected){
            New-NetFirewallRule -Name $spec.name -DisplayName $spec.display -Direction Inbound -Action Allow -Program $spec.program -Protocol $spec.protocol -LocalPort $spec.port -LocalAddress $NodeAddress -RemoteAddress '100.64.0.0/10' -Profile Any | Out-Null
        }
    }catch{Remove-OwnedRules;throw}
}elseif(Test-Path -LiteralPath $Snapshot){
    $receipt=Get-Content -LiteralPath $Snapshot -Raw | ConvertFrom-Json
    if($receipt.format -ne 1 -or $receipt.address -ne $NodeAddress -or @($receipt.rules).Count -ne 2 -or (Compare-Object @($receipt.rules) @($expected | ForEach-Object {$_.name}))){throw 'Invalid Tailscale firewall receipt.'}
    Remove-OwnedRules
}
Write-Output 'Tailscale-only firewall rules updated; existing public rules and router mappings were left unchanged.'

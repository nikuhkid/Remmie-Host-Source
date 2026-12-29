param(
    [Parameter(Mandatory=$true)][ValidateSet('check','apply','restore')][string]$Action,
    [Parameter(Mandatory=$true)][string]$NodeAddress,
    [Parameter(Mandatory=$true)][string]$Root
)
$ErrorActionPreference='Stop'
$ip=[Net.IPAddress]::Parse($NodeAddress);$bytes=$ip.GetAddressBytes()
if($bytes.Length -ne 4 -or $bytes[0] -ne 100 -or $bytes[1] -lt 64 -or $bytes[1] -gt 127){throw 'Expected this node''s Tailscale IPv4 address.'}
$installed=[IO.Path]::GetFullPath((Join-Path $env:ProgramFiles 'RemmieHost'))
if([IO.Path]::GetFullPath($Root) -ne $installed){throw 'Unexpected installed program root.'}
$name='RemmieHost-Tailscale-RelayHTTPS';$program=Join-Path $installed 'remmie-relay.exe'
$rule=Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
if($rule){
    $app=$rule | Get-NetFirewallApplicationFilter;$port=$rule | Get-NetFirewallPortFilter;$address=$rule | Get-NetFirewallAddressFilter
    $sources=@($address.RemoteAddress)
    if($app.Program -ne $program -or [string]$port.Protocol -ne 'TCP' -or [string]$port.LocalPort -ne '443' -or [string]$address.LocalAddress -ne $NodeAddress -or $sources.Count -ne 1 -or $sources[0] -notin @('100.64.0.0/10','100.64.0.0/255.192.0.0') -or [string]$rule.Direction -ne 'Inbound' -or [string]$rule.Action -ne 'Allow'){
        throw 'The Tailscale relay rule differs from its expected scope; existing rule left unchanged.'
    }
}
$created=$false
if($Action -eq 'apply' -and -not $rule){
    if(-not (Test-Path -LiteralPath $program -PathType Leaf)){throw 'The installed relay binary is missing.'}
    New-NetFirewallRule -Name $name -DisplayName 'Remmie Host Tailscale relay HTTPS' -Direction Inbound -Action Allow -Program $program -Protocol TCP -LocalPort 443 -LocalAddress $NodeAddress -RemoteAddress '100.64.0.0/10' -Profile Any | Out-Null
    $created=$true
}elseif($Action -eq 'restore' -and $rule){Remove-NetFirewallRule -Name $name}
@{rule=$name;exists=($null -ne $rule -or $created);created=$created;localAddress=$NodeAddress;remoteAddress='100.64.0.0/10';program=$program} | ConvertTo-Json -Compress

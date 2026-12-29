param(
    [Parameter(Mandatory=$true)][ValidateSet('apply','restore')][string]$Action,
    [Parameter(Mandatory=$true)][string]$LocalAddress,
    [Parameter(Mandatory=$true)][string]$Root
)
$ErrorActionPreference='Stop'
$expected=[IO.Path]::GetFullPath((Join-Path $env:ProgramFiles 'RemmieHost'))
if([IO.Path]::GetFullPath($Root) -ne $expected){throw 'Unexpected installed root.'}
$ip=[Net.IPAddress]::Parse($LocalAddress)
if($ip.AddressFamily -ne [Net.Sockets.AddressFamily]::InterNetwork -or [Net.IPAddress]::IsLoopback($ip)){throw 'Expected the existing LAN IPv4 address.'}
$name='RemmieHost-LocalRelay-HTTPS'
$program=Join-Path $expected 'remmie-relay.exe'
$rule=Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
if($Action -eq 'apply'){
    if($rule){throw 'Local relay rule already exists; refusing to replace it.'}
    New-NetFirewallRule -Name $name -DisplayName 'Remmie Host local relay HTTPS and TURN' -Direction Inbound -Action Allow -Program $program -Protocol TCP -LocalPort 443 -LocalAddress $LocalAddress -Profile Any | Out-Null
} elseif($rule){
    $app=$rule | Get-NetFirewallApplicationFilter
    $port=$rule | Get-NetFirewallPortFilter
    $address=$rule | Get-NetFirewallAddressFilter
    if($app.Program -ne $program -or [string]$port.Protocol -ne 'TCP' -or [string]$port.LocalPort -ne '443' -or [string]$address.LocalAddress -ne $LocalAddress){throw 'Local relay rule differs; refusing to remove it.'}
    Remove-NetFirewallRule -Name $name
}
Write-Output 'Local relay rule updated. Original Remmie firewall rules were preserved.'

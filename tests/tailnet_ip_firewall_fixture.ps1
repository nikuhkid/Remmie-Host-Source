param([string]$Helper,[string]$Fixture)
$ErrorActionPreference='Stop'
# Function mocks in a child process. No real firewall cmdlets are invoked.
$fixtureRoot=(Resolve-Path -LiteralPath $Fixture).Path
if([IO.Path]::GetFileName($fixtureRoot) -notlike 'remmie-tailnet-fw-*'){throw 'Expected the owned temporary fixture directory'}
$env:ProgramFiles=Join-Path $fixtureRoot 'programs'
$root=[IO.Path]::GetFullPath((Join-Path $env:ProgramFiles 'RemmieHost'))
if(-not $root.StartsWith($fixtureRoot+'\',[StringComparison]::OrdinalIgnoreCase)){throw 'Fixture target escaped its owned directory'}
$global:rules=@{existing=[pscustomobject]@{Program='untouched'}}
function Get-NetFirewallRule{param($Name,$ErrorAction)if($global:rules.ContainsKey($Name)){$global:rules[$Name]}}
function Get-NetFirewallApplicationFilter{param([Parameter(ValueFromPipeline=$true)]$Rule)process{$Rule}}
function Get-NetFirewallPortFilter{param([Parameter(ValueFromPipeline=$true)]$Rule)process{$Rule}}
function Get-NetFirewallAddressFilter{param([Parameter(ValueFromPipeline=$true)]$Rule)process{$Rule}}
function New-NetFirewallRule{
 param($Name,$DisplayName,$Direction,$Action,$Program,$Protocol,$LocalPort,$LocalAddress,$RemoteAddress,$Profile)
 $global:rules[$Name]=[pscustomobject]@{Name=$Name;Program=$Program;Protocol=$Protocol;LocalPort=$LocalPort;LocalAddress=$LocalAddress;RemoteAddress=$RemoteAddress;Direction=$Direction;Action=$Action}
}
function Remove-NetFirewallRule{param($Name)[void]$global:rules.Remove($Name)}
function Assert($ok,$why){if(-not $ok){throw $why}}
[IO.Directory]::CreateDirectory($root)|Out-Null
[IO.File]::WriteAllText((Join-Path $root 'remmie-relay.exe'),'fixture')
$options=@{NodeAddress='100.90.80.70';Root=$root}
$r=& $Helper @options -Action apply | ConvertFrom-Json
Assert $r.created 'First apply did not report creating its rule'
$r=& $Helper @options -Action apply | ConvertFrom-Json
Assert (-not $r.created) 'Reapply should preserve its own matching rule'
$name='RemmieHost-Tailscale-RelayHTTPS';$rule=$global:rules[$name]
Assert ($rule.RemoteAddress -eq '100.64.0.0/10' -and $rule.LocalAddress -eq '100.90.80.70' -and $rule.LocalPort -eq '443' -and $rule.Protocol -eq 'TCP' -and $rule.Program -eq (Join-Path $root 'remmie-relay.exe')) 'Rule scope was broadened'
& $Helper @options -Action restore | Out-Null
Assert ($global:rules.Count -eq 1 -and $global:rules.existing.Program -eq 'untouched') 'Rollback changed an existing rule'
$global:rules[$name]=[pscustomobject]@{Program='another owner'}
$rejected=$false;try{& $Helper @options -Action apply | Out-Null}catch{$rejected=$true}
Assert ($rejected -and $global:rules[$name].Program -eq 'another owner') 'Name collision was overwritten'
Write-Output 'PASS: tailnet relay scope, idempotency, rollback and collision refusal'

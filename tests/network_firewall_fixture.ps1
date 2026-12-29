param([string]$Helper,[string]$Fixture)
$ErrorActionPreference='Stop'
# Child-process mocks only. No real NetSecurity cmdlet is called.
$fixtureRoot=(Resolve-Path -LiteralPath $Fixture).Path
if(-not $fixtureRoot.StartsWith(([IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\network-update-fixtures.local'))+'\'),[StringComparison]::OrdinalIgnoreCase)){throw 'Expected the owned network fixture directory'}
$env:ProgramFiles=Join-Path $fixtureRoot 'programs'
$env:ProgramData=Join-Path $fixtureRoot 'data'
$global:fakeRules=@{public=[pscustomobject]@{Name='public';Program='unchanged'}}
$global:fakeFail=''
function Get-NetFirewallRule { param($Name,$ErrorAction) if($global:fakeRules.ContainsKey($Name)){$global:fakeRules[$Name]} }
function Get-NetFirewallApplicationFilter { param([Parameter(ValueFromPipeline=$true)]$Rule) process{$Rule} }
function Get-NetFirewallPortFilter { param([Parameter(ValueFromPipeline=$true)]$Rule) process{$Rule} }
function Get-NetFirewallAddressFilter { param([Parameter(ValueFromPipeline=$true)]$Rule) process{$Rule} }
function New-NetFirewallRule {
    param($Name,$DisplayName,$Direction,$Action,$Program,$Protocol,$LocalPort,$LocalAddress,$RemoteAddress,$Profile)
    if($Name -eq $global:fakeFail){throw 'Synthetic second-rule failure'}
    $global:fakeRules[$Name]=[pscustomobject]@{Name=$Name;Program=$Program;Protocol=$Protocol;LocalPort=$LocalPort;LocalAddress=$LocalAddress;RemoteAddress=$RemoteAddress.Replace('/10','/255.192.0.0')}
}
function Remove-NetFirewallRule {param($Name) $global:fakeRules.Remove($Name)}
function Assert($Condition,$Message){if(-not $Condition){throw $Message}}
$root=Join-Path $env:ProgramFiles 'RemmieHost'
$base=Join-Path $env:ProgramData 'RemmieHost\app.local\update-backups.local'
$ruleOptions=@{NodeAddress='100.90.80.70';Root=$root}
$receipt=Join-Path $base 'first.json'
& $Helper @ruleOptions -Action apply -Snapshot $receipt | Out-Null
Assert ($global:fakeRules.Count -eq 3) 'Expected two new rules alongside untouched public rule'
foreach($name in @('RemmieHost-Tailscale-HTTPS','RemmieHost-Tailscale-WebRTC')){
    $rule=$global:fakeRules[$name]
    Assert ($rule.LocalAddress -eq '100.90.80.70' -and $rule.RemoteAddress -eq '100.64.0.0/255.192.0.0') 'Private address scope was widened'
}
& $Helper @ruleOptions -Action restore -Snapshot $receipt | Out-Null
Assert ($global:fakeRules.Count -eq 1 -and $global:fakeRules.public.Program -eq 'unchanged') 'Rollback changed public rules'
$global:fakeFail='RemmieHost-Tailscale-WebRTC'
$failed=$false
try{& $Helper @ruleOptions -Action apply -Snapshot (Join-Path $base 'second.json') | Out-Null}catch{$failed=$true}
Assert ($failed -and $global:fakeRules.Count -eq 1) 'Partial apply was not rolled back'
$global:fakeFail=''
$global:fakeRules['RemmieHost-Tailscale-HTTPS']=[pscustomobject]@{Program='another owner'}
$failed=$false
try{& $Helper @ruleOptions -Action apply -Snapshot (Join-Path $base 'third.json') | Out-Null}catch{$failed=$true}
Assert ($failed -and $global:fakeRules['RemmieHost-Tailscale-HTTPS'].Program -eq 'another owner') 'Name collision changed an existing rule'
Write-Output 'PASS: private scope, public preservation, rollback, collision refusal'

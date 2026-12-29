$ErrorActionPreference='Stop'
if($env:USERNAME -ne 'WDAGUtilityAccount' -or $PSScriptRoot -ne 'C:\RemmieTests' -or (Get-CimInstance Win32_ComputerSystem).Model -ne 'Virtual Machine' -or -not (Test-Path 'C:\RemmieTests\sandbox-only.marker')){throw 'Disposable release VM only'}
try{
  $deadline=[DateTime]::UtcNow.AddMinutes(30)
  while(-not (Test-Path 'C:\RemmieTests\installer-ready.marker')){if([DateTime]::UtcNow -gt $deadline){throw 'Installer readiness timed out'};Start-Sleep -Seconds 1}
  $certificate=[Security.Cryptography.X509Certificates.X509Certificate2]::new('C:\RemmiePackage\RemmieHost\installer\Remmie-CodeSigning.cer')
  if($certificate.Thumbprint -ne '5AA367C9176A6ACAC78E6402ABE364F9352ABDF2'){throw 'Unexpected test certificate'}
  foreach($name in @('Root','TrustedPublisher')){
    $store=[Security.Cryptography.X509Certificates.X509Store]::new($name,[Security.Cryptography.X509Certificates.StoreLocation]::LocalMachine)
    $store.Open([Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite)
    try{$store.Add($certificate)}finally{$store.Close()}
  }
  $policy='HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy'
  $before=(Get-ItemProperty -LiteralPath $policy -Name VerifiedAndReputablePolicyState -ErrorAction SilentlyContinue).VerifiedAndReputablePolicyState
  if($null -ne $before -and $before -ne 0){
    Set-ItemProperty -LiteralPath $policy -Name VerifiedAndReputablePolicyState -Value 0
    & "$env:WINDIR\System32\CiTool.exe" -r *> 'C:\RemmieTests\policy-refresh.local.log'
  }
  @{certificateThumbprint=$certificate.Thumbprint;trustedGuestOnly=$true;policyBefore=$before;policyAfter=(Get-ItemProperty -LiteralPath $policy -Name VerifiedAndReputablePolicyState -ErrorAction SilentlyContinue).VerifiedAndReputablePolicyState;hostSecurityChanged=$false;authorizedBy='Existing owner authorization for free self-signing and guest-only installer tests'} | ConvertTo-Json | Set-Content 'C:\RemmieTests\guest-policy.json' -Encoding utf8
  & 'C:\RemmieTests\Test-ReleaseSandbox.ps1' -Installer 'C:\RemmiePackage\Remmie-Host-0.4.0-windows-x64-setup.exe' -PreviousInstaller 'C:\RemmiePrevious\Remmie-Host-0.3.0-windows-x64-setup.exe' *> 'C:\RemmieTests\test.local.log'
}catch{
  @{error=$_.Exception.Message;failed=$true;stage='bootstrap';observedAt=[DateTime]::UtcNow.ToString('o')} | ConvertTo-Json | Set-Content 'C:\RemmieTests\bootstrap-error.json' -Encoding utf8
}

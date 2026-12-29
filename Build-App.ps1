$ErrorActionPreference = 'Stop'
& "$PSScriptRoot\Build-Icon.ps1"
$version=(Get-Content -LiteralPath "$PSScriptRoot\VERSION" -Raw).Trim()
if($version -notmatch '^\d+\.\d+\.\d+$'){throw 'Invalid release version.'}
New-Item -ItemType Directory -Path "$PSScriptRoot\build" -Force | Out-Null
$metadata=Join-Path $PSScriptRoot 'build\Version.cs'
[IO.File]::WriteAllText($metadata,('[assembly:System.Reflection.AssemblyTitle("Remmie Host")][assembly:System.Reflection.AssemblyProduct("Remmie Host")][assembly:System.Reflection.AssemblyVersion("'+$version+'.0")][assembly:System.Reflection.AssemblyFileVersion("'+$version+'.0")]'))
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) { throw 'The Windows .NET Framework C# compiler was not found.' }
& $compiler /nologo /target:winexe /platform:anycpu /reference:System.Windows.Forms.dll /reference:System.Web.Extensions.dll /reference:Microsoft.CSharp.dll "/win32icon:$PSScriptRoot\native\Remmie.ico" "/out:$PSScriptRoot\Remmie Host.exe" "$PSScriptRoot\native\HostLauncher.cs" "$PSScriptRoot\native\UpdateRelaunch.cs" $metadata
if ($LASTEXITCODE -ne 0) { throw 'Host launcher compilation failed.' }
& $compiler /nologo /target:exe /platform:x64 /reference:System.ServiceProcess.dll /reference:System.Web.Extensions.dll /reference:System.Security.dll "/win32icon:$PSScriptRoot\native\Remmie.ico" "/out:$PSScriptRoot\RemmieServices.exe" "$PSScriptRoot\native\WindowsServices.cs" $metadata
if ($LASTEXITCODE -ne 0) { throw 'Windows service compilation failed.' }

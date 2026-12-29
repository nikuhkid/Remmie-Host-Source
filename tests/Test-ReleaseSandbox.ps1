param([Parameter(Mandatory=$true)][string]$Installer,[string]$PreviousInstaller,[string]$Output='C:\RemmieTests\result.json',[switch]$ResumeUpgrade)
$ErrorActionPreference='Stop'
# This test installs/removes services. Never run it on the development or live host.
if($env:USERNAME -ne 'WDAGUtilityAccount' -or $PSScriptRoot -ne 'C:\RemmieTests' -or -not (Test-Path -LiteralPath 'C:\RemmieTests\sandbox-only.marker')){throw 'This test is restricted to the disposable Windows Sandbox mapping.'}
$root=Join-Path $env:ProgramFiles 'RemmieHost'
$data=Join-Path $env:ProgramData 'RemmieHost'
$expectedVersion=[regex]::Match([IO.Path]::GetFileName($Installer),'Remmie-Host-(\d+\.\d+\.\d+)-windows-x64-setup\.exe').Groups[1].Value
if(-not $expectedVersion){throw 'Installer name does not identify a release version'}
$env:REMMIE_EXPECTED_VERSION=$expectedVersion
$previousVersion=if($PreviousInstaller){[regex]::Match([IO.Path]::GetFileName($PreviousInstaller),'Remmie-Host-(\d+\.\d+\.\d+)-windows-x64-setup\.exe').Groups[1].Value}else{''}
$report=@{startedAt=[DateTime]::UtcNow.ToString('o');installerSHA256=(Get-FileHash -LiteralPath $Installer -Algorithm SHA256).Hash.ToLowerInvariant();checks=@();passed=$false;windowsSandboxOnly=$true}
function Save-Report{[IO.File]::WriteAllText($Output,($report | ConvertTo-Json -Depth 8),[Text.UTF8Encoding]::new($false))}
function Check([bool]$value,[string]$name){if(-not $value){throw $name};$report.checks+=@{name=$name;passed=$true};Save-Report}
function Run-Setup([string]$path,[string]$options){
    $process=Start-Process -FilePath $path -ArgumentList $options -PassThru -WindowStyle Hidden
    $processHandle=$process.Handle
    if(-not $process.WaitForExit(300000)){throw 'Setup process timed out.'}
    if($process.ExitCode -ne 0){
        $detail='';$resultPath=Join-Path $env:APPDATA 'RemmieHost\setup-result.local.json'
        if(Test-Path -LiteralPath $resultPath){$detail=(Get-Content -LiteralPath $resultPath -Raw | ConvertFrom-Json).detail}
        throw ('Setup failed with exit code '+$process.ExitCode+': '+$detail)
    }
    if([IO.Path]::GetFileName($path) -eq 'Uninstall.exe'){
        # NSIS relaunches from a temporary copy. Removing the application root
        # is an intermediate step, before updater/registry/state cleanup.
        $deadline=[DateTime]::UtcNow.AddSeconds(60)
        do{
            $manager=@(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object {$_.CommandLine -and $_.CommandLine.Contains((Join-Path $root 'installer\Manage-Install.ps1')) -and $_.CommandLine.Contains('-Action Uninstall')})
            $pending=(Test-Path -LiteralPath $root) -or (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\RemmieHost') -or (Test-Path (Join-Path $env:ProgramFiles 'RemmieHostUpdates')) -or $manager.Count -gt 0
            if($options.Contains('/REMOVESTATE=1')){$pending=$pending -or (Test-Path -LiteralPath $data)}
            if(-not $pending){break}
            Start-Sleep -Milliseconds 250
        }while([DateTime]::UtcNow -lt $deadline)
        if($pending){throw 'Temporary uninstaller did not finish its complete cleanup'}
    }
}
function Python([string]$code){
    Push-Location -LiteralPath $root
    try{
        $previousPreference=$ErrorActionPreference;$ErrorActionPreference='Continue'
        & (Join-Path $root 'runtime\python.exe') -B -c $code 2> 'C:\RemmieTests\python-error.local.log'
        $exitCode=$LASTEXITCODE;$ErrorActionPreference=$previousPreference
        if($exitCode -ne 0){throw ('Installed Python check failed: '+(Get-Content 'C:\RemmieTests\python-error.local.log' -Raw))}
    }finally{Pop-Location}
}
if($ResumeUpgrade){
    $prior=Get-Content $Output -Raw | ConvertFrom-Json
    if($prior.installerSHA256 -ne $report.installerSHA256 -or -not $prior.windowsSandboxOnly -or $prior.passed){throw 'Resume requires the same unfinished guest installer test'}
    $report=@{};foreach($property in $prior.PSObject.Properties){$report[$property.Name]=$property.Value}
    $report.resumedReason=$report.error;$report.Remove('error');$report.Remove('finishedAt')
    $report.resumedUpgradeAt=[DateTime]::UtcNow.ToString('o')
}
Save-Report
try {
    if(-not $ResumeUpgrade){
    Check (-not (Test-Path -LiteralPath $root)) 'clean machine has no existing Remmie installation'
    Check ((Get-AuthenticodeSignature -LiteralPath $Installer).Status -eq 'Valid') 'exact installer signature validates in the explicitly trusted disposable VM'
    Run-Setup $Installer '/S'
    foreach($binary in @('Remmie Host.exe','RemmieServices.exe','remmie-relay.exe','Uninstall.exe')){
        Check ((Get-AuthenticodeSignature -LiteralPath (Join-Path $root $binary)).Status -eq 'Valid') ('private signature validates in the explicitly trusted test VM: '+$binary)
    }
    Check (Test-Path -LiteralPath (Join-Path $root 'Uninstall.exe')) 'standalone setup installs the native uninstaller'
    Check ((Get-Service -Name RemmieDesktopBroker).Status -eq 'Running') 'broker service runs after installation'
    Check ((Get-CimInstance Win32_Service -Filter "Name='RemmieDesktopBroker'").StartName -eq 'LocalSystem') 'broker has the intended service identity'
    Check ((Get-CimInstance Win32_Service -Filter "Name='RemmieTransport'").StartName -eq 'NT SERVICE\RemmieTransport') 'transport has the dedicated non-admin service identity'
    Check ((Get-Content -LiteralPath (Join-Path $data 'app.local\desired.local.json') -Raw | ConvertFrom-Json).sharing -eq $false) 'fresh installation never starts sharing'
    Check (-not (Test-Path -LiteralPath (Join-Path $data 'app.local\settings.local.json'))) 'no endpoint or password is bundled'
    Check ((Get-Content (Join-Path $root 'VERSION') -Raw).Trim() -eq $expectedVersion) 'current release version is installed'
    Check ((Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\RemmieHost').DisplayVersion -eq $expectedVersion) 'Windows Apps registration has the current release version'
    $relayModules=(& (Join-Path $root 'remmie-relay.exe') list-modules) -join "`n"
    Check ($LASTEXITCODE -eq 0 -and $relayModules.Contains('layer4.matchers.remmie_stun') -and $relayModules.Contains('remmie_turn')) 'bundled relay contains the actual TCP/TLS TURN multiplexer'
    Check ((Get-Content (Join-Path $root 'runtime-update.json') -Raw | ConvertFrom-Json).localRelayEnabled -eq $true) 'local relay activation flag is enabled in installed runtime metadata'
    $relayRule=Get-NetFirewallRule -Name RemmieHost-LocalRelay-HTTPS
    $relayProgram=$relayRule | Get-NetFirewallApplicationFilter
    $relayPort=$relayRule | Get-NetFirewallPortFilter
    $relayAddress=$relayRule | Get-NetFirewallAddressFilter
    Check ($relayProgram.Program -eq (Join-Path $root 'remmie-relay.exe') -and [string]$relayPort.LocalPort -eq '443' -and [string]$relayAddress.LocalAddress -ne 'Any') 'local relay firewall rule is bound to its installed binary and a specific local address'
    $env:REMMIE_STATE_ROOT=$data
    Python @'
import os,json,tkinter,secrets
from pathlib import Path
from remmie.host_control import Control
from remmie.host_app import HostApp,MODULES
from remmie.session import Password
from remmie.host_config import save
from remmie.profiles import PROFILES
from remmie.h264_software import SoftwareH264Encoder
import av
from fractions import Fraction
from remmie.service_bridge import service_command,DesktopBridge,BridgeCapture
import subprocess,time
root=Path.cwd();control=Control(root);config=control.configuration()
assert config['network']['caddy']==str(root/'caddy.exe')
assert config['access']['password_verifier'] is None and not config['network']['hostname']
assert config['files']['unlimited'] and PROFILES['office']['fps']==30
assert PROFILES['gaming']['routes']==('h264-hardware','av1','h264-software','vp9')
assert all('vp8' not in p['routes'] for p in PROFILES.values())
encoder=SoftwareH264Encoder(maximum=12_000_000,frame_rate=lambda:60);encoder.target_bitrate=8_000_000
try:
    frame=av.VideoFrame(640,360,'yuv420p');frame.pts=0;frame.time_base=Fraction(1,90000)
    for plane in frame.planes:plane.update(bytes(plane.buffer_size))
    packets,stamp=encoder.encode(frame,True);assert packets and encoder.codec.framerate==60 and encoder.codec.bit_rate==8_000_000
finally:encoder.close()
status=service_command('status');assert not status['desired'] and not status['host_alive'] and not status['agent']
window=tkinter.Tk();window.withdraw();app=HostApp(window,control)
assert app.page=='Main'
assert app.visible_pages()==('Main','Permissions','Settings','About')
from remmie.updates import channel,build
assert channel(root)['origin'].startswith('https://') and build(root)['display_version']==os.environ['REMMIE_EXPECTED_VERSION']
app.mode.set('Advanced')
for page in MODULES:app.render(page);window.update_idletasks()
from remmie.about import catalogue,licence_text
components=catalogue(root);assert len(components)>100
for component in components:assert licence_text(root,component)
window.destroy()
try:
    control.start()
    raise AssertionError('A fresh host started without a password')
except ValueError as error:assert 'password' in str(error).lower()
assert not service_command('status')['desired']
password=secrets.token_urlsafe(24)
config['access']['password_verifier']=Password(password).record()
save(control.config_path,config)
assert not config['network']['hostname']
control.start()
fixture_agent=fixture_entry=None
try:
    import ctypes
    console=ctypes.windll.kernel32.WTSGetActiveConsoleSessionId()
    if console == -1:
        # Sandbox exposes an RDP session but no physical console. Exercise the
        # installed entrypoint and native worker in its existing user session;
        # this is deliberately not evidence of broker console/boot selection.
        session=ctypes.c_uint();assert ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(),ctypes.byref(session))
        fixture_agent=subprocess.Popen([str(root/'RemmieServices.exe'),'--agent',str(session.value)],creationflags=subprocess.CREATE_NO_WINDOW)
        DesktopBridge(session.value).call('state')
        fixture_entry=subprocess.Popen([str(root/'runtime/python.exe'),'-B','-m','remmie.service_entry','--state-root',str(Path(os.environ['REMMIE_STATE_ROOT'])),'--session',str(session.value)],creationflags=subprocess.CREATE_NO_WINDOW)
    Path('C:/RemmieTests/native-console-fixture.json').write_text(json.dumps({'physicalConsoleAvailable':console!=-1,'installedUserSessionEntrypointFixture':console==-1,'brokerBootSelectionTested':False}))
    deadline=time.monotonic()+90
    while not control.status()['ready']:
        if time.monotonic()>deadline:raise AssertionError('DNS-free native host startup timed out: '+control.status()['last_error'])
        time.sleep(.2)
    import asyncio,ssl,aiohttp
    from aiortc import RTCPeerConnection,RTCConfiguration,RTCSessionDescription
    from remmie.local_network import ca_file,export_certificate
    data=Path(os.environ['REMMIE_STATE_ROOT']);state=data/'direct.local'
    runtime=json.loads((state/'runtime.local.json').read_text('utf-8'))
    assert runtime['mapping_description'] is None and runtime['network_modes']==['local']
    origin=runtime['health_url'].removesuffix('/api/health')
    async def check():
        context=ssl.create_default_context(cafile=str(ca_file(state)))
        peer=RTCPeerConnection(RTCConfiguration(iceServers=[]));peer.addTransceiver('video',direction='recvonly')
        channel=peer.createDataChannel('remmie-control-v1');ready=asyncio.Event();picture=asyncio.Event()
        @peer.on('track')
        def track_received(track):
            async def receive():
                frame=await track.recv();assert frame.width>0;picture.set()
            asyncio.create_task(receive())
        @channel.on('open')
        def opened():channel.send(json.dumps({'type':'auth','password':password}))
        @channel.on('message')
        def message(raw):
            if json.loads(raw).get('type')=='ready':ready.set()
        try:
            async with aiohttp.ClientSession() as client:
                async with client.get(origin+'/api/health',ssl=context) as response:assert response.status==200
                async with client.get(origin+'/api/ice',ssl=context) as response:assert (await response.json())['iceServers']==[]
                await peer.setLocalDescription(await peer.createOffer())
                async with client.post(origin+'/api/offer',ssl=context,json={'type':peer.localDescription.type,'sdp':peer.localDescription.sdp,'codec':'H264','h264Encoder':'software'}) as response:
                    assert response.status==200;answer=await response.json()
                await peer.setRemoteDescription(RTCSessionDescription(**answer))
                await asyncio.wait_for(ready.wait(),20);await asyncio.wait_for(picture.wait(),20)
        finally:await peer.close()
    asyncio.run(check())
    exported=Path('C:/RemmieTests/LAN-HTTPS-test.cer');assert len(export_certificate(state,exported))==64
finally:
    control.stop()
    for process in (fixture_entry,fixture_agent):
        if process and process.poll() is None:process.terminate();process.wait(timeout=5)

control.set_mode('Advanced')
control.set_close_action('tray')
session=2147000010
agent=subprocess.Popen([str(root/'RemmieServices.exe'),'--agent',str(session)],creationflags=subprocess.CREATE_NO_WINDOW)
try:
    bridge=DesktopBridge(session);capture=BridgeCapture(bridge,1,640,360);frame,bounds=capture.grab()
    assert frame.width>0 and frame.height>0 and frame.width<=640 and bounds[2]>0
finally:agent.terminate();agent.wait(timeout=5)
print('Installed runtime, first-run UI, owner pipe and native capture passed; no input injected or frames saved.')
'@
    Check $true 'bundled imports, first-run GUI, all modules, owner control pipe and native RAM capture work'
    Check $true 'password gate and installed native pipeline work without DNS: own CA HTTPS and authenticated video; Sandbox user-session fixture when no physical console exists'
    Check $true 'installed profile chains, unlimited file setting and software-H264 60 FPS target are available without a GPU'
    $env:REMMIE_UPDATE_TEST_INSTALLER=$Installer
    Python @'
import base64,hashlib,json,shutil,os
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from remmie.updates import build
root=Path.cwd();fixture=Path('C:/RemmieUpdateFixture');fixture.mkdir(exist_ok=True)
setup=fixture/Path(os.environ['REMMIE_UPDATE_TEST_INSTALLER']).name
shutil.copy2(os.environ['REMMIE_UPDATE_TEST_INSTALLER'],setup)
key=Ed25519PrivateKey.generate();config=json.loads((root/'update-channel.json').read_text('utf-8'))
(fixture/'original-channel.json').write_text(json.dumps(config))
config['public_key']=base64.b64encode(key.public_key().public_bytes_raw()).decode()
(root/'update-channel.json').write_text(json.dumps(config))
with setup.open('rb') as file:digest=hashlib.file_digest(file,'sha256').hexdigest()
value={'format':1,'product':'RemmieHost','platform':'windows-x64','version':build(root)['display_version'],'sequence':build(root)['sequence']+1,
       'notes':'Owned same-installer execution fixture; not a future release acceptance claim.',
       'asset_id':1,'filename':setup.name,'bytes':setup.stat().st_size,'sha256':digest}
raw=json.dumps(value,separators=(',',':')).encode()
envelope={'payload':base64.b64encode(raw).decode(),'signature':base64.b64encode(key.sign(raw)).decode()}
(fixture/'request.json').write_text(json.dumps({'envelope':envelope,'package':str(setup)}))
(fixture/'settings-before.txt').write_text(hashlib.sha256((Path(os.environ['REMMIE_STATE_ROOT'])/'app.local/settings.local.json').read_bytes()).hexdigest())
from remmie.host_control import Control
Control(root).set_close_action('tray')
(Path(os.environ['REMMIE_STATE_ROOT'])/'app.local/update-preferences.local.json').write_text(json.dumps({'automatic':False}))
'@
    $gui=Start-Process -FilePath (Join-Path $root 'runtime\pythonw.exe') -ArgumentList @('-B','-m','remmie.host_app') -WorkingDirectory $root -PassThru -WindowStyle Hidden
    $guiHandle=$gui.Handle
    Start-Sleep -Seconds 2
    Check (-not $gui.HasExited) 'updater fixture begins with the installed close-to-tray GUI still running'
    $helper=Join-Path $root 'installer\Install-ApprovedUpdate.ps1'
    $execution=Start-Process -FilePath "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe" -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',('"'+$helper+'"'),'-RequestFile','C:\RemmieUpdateFixture\request.json','-Quiet') -PassThru -WindowStyle Hidden -RedirectStandardError 'C:\RemmieTests\update-helper-error.local.log' -RedirectStandardOutput 'C:\RemmieTests\update-helper-output.local.log'
    $executionHandle=$execution.Handle
    if(-not $execution.WaitForExit(300000)){throw 'The updater execution fixture timed out'}
    $report.updaterExitCode=$execution.ExitCode
    $setupResult=Join-Path $env:APPDATA 'RemmieHost\setup-result.local.json'
    if(Test-Path -LiteralPath $setupResult){Copy-Item -LiteralPath $setupResult -Destination 'C:\RemmieTests\updater-setup-result.json'}
    if($execution.ExitCode -ne 0){
        $report.updaterError=Get-Content 'C:\RemmieTests\update-helper-error.local.log' -Raw
        $report.updaterOutput=Get-Content 'C:\RemmieTests\update-helper-output.local.log' -Raw
        Save-Report
    }
    Check ($execution.ExitCode -eq 0) 'protected update helper verifies and executes the exact owned installer in the disposable VM'
    Check ($gui.HasExited) 'installer closes the installed GUI even with close-to-tray configured'
    Python @'
import hashlib,json,os
from pathlib import Path
root=Path.cwd();fixture=Path('C:/RemmieUpdateFixture')
assert json.loads((root/'update-channel.json').read_text())==json.loads((fixture/'original-channel.json').read_text())
assert hashlib.sha256((Path(os.environ['REMMIE_STATE_ROOT'])/'app.local/settings.local.json').read_bytes()).hexdigest()==(fixture/'settings-before.txt').read_text()
assert not json.loads((Path(os.environ['REMMIE_STATE_ROOT'])/'app.local/desired.local.json').read_text())['sharing']
'@
    Check $true 'installer launched by the updater restores the packaged channel and preserves saved settings and stopped intent'
    $settings=Join-Path $data 'app.local\settings.local.json'
    $settingsHash=(Get-FileHash -LiteralPath $settings -Algorithm SHA256).Hash
    $module=Join-Path $root 'remmie\host_control.py'
    $originalHash=(Get-FileHash -LiteralPath $module -Algorithm SHA256).Hash
    Add-Content -LiteralPath $module -Value '# controlled repair test'
    Run-Setup $Installer '/S'
    Check ((Get-FileHash -LiteralPath $module -Algorithm SHA256).Hash -eq $originalHash) 'rerunning setup repairs changed application files'
    Check ((Get-FileHash -LiteralPath $settings -Algorithm SHA256).Hash -eq $settingsHash) 'repair preserves local settings and verifier byte-for-byte'
    Check ((Get-Content -LiteralPath (Join-Path $data 'app.local\desired.local.json') -Raw | ConvertFrom-Json).sharing -eq $false) 'repair preserves deliberate stopped sharing state'
    Check ((Get-Content -LiteralPath (Join-Path $data 'app.local\ui.local.json') -Raw | ConvertFrom-Json).mode -eq 'Advanced') 'repair preserves presentation preference'
    Run-Setup (Join-Path $root 'Uninstall.exe') '/S'
    Check (-not (Test-Path -LiteralPath $root)) 'uninstall removes application files'
    Check (-not (Test-Path -LiteralPath (Join-Path $env:ProgramFiles 'RemmieHostUpdates'))) 'uninstall removes only the owned protected update staging directory'
    Check (-not (Get-Service -Name RemmieDesktopBroker,RemmieTransport -ErrorAction SilentlyContinue)) 'uninstall removes both services'
    Check (-not (Get-NetFirewallRule -Name RemmieHost-HTTPS,RemmieHost-WebRTC,RemmieHost-LocalRelay-HTTPS -ErrorAction SilentlyContinue)) 'uninstall removes the owned public and local relay firewall rules'
    Check ((Get-FileHash -LiteralPath $settings -Algorithm SHA256).Hash -eq $settingsHash) 'normal uninstall keeps local settings'
    Run-Setup $Installer '/S'
    Check ((Get-FileHash -LiteralPath $settings -Algorithm SHA256).Hash -eq $settingsHash) 'reinstall reuses retained settings'
    Run-Setup (Join-Path $root 'Uninstall.exe') '/S /REMOVESTATE=1'
    Check (-not (Test-Path -LiteralPath $data)) 'explicit remove-settings option deletes local state'
    }
    if($PreviousInstaller){
        if(-not $ResumeUpgrade){
            Run-Setup $PreviousInstaller '/S'
            Check ((Get-Content (Join-Path $root 'VERSION') -Raw).Trim() -eq $previousVersion) 'previous published installer supplies the actual upgrade baseline'
        }elseif((Get-Content (Join-Path $root 'VERSION') -Raw).Trim() -ne $previousVersion){throw 'Resume requires the existing original baseline'}
        $env:REMMIE_STATE_ROOT=$data
        Python @'
import secrets
from pathlib import Path
from remmie.host_control import Control
from remmie.host_config import save
from remmie.session import Password
control=Control(Path.cwd());value=control.configuration()
value['network']['hostname']='upgrade-test.invalid';value['access']['password_verifier']=Password(secrets.token_urlsafe(24)).record()
value['network'].update(mode='both',tailscale_hostname='upgrade-fixture.tail.ts.net')
value['input'].update(mouse=False,immersive_keyboard=False)
value['sound']['bitrate_kbps']=256
save(control.config_path,value);control.set_mode('Advanced');control.set_close_action('tray')
import hashlib,json
state=control.config_path.parent
files=[p for p in state.glob('*settings.local.json') if p.is_file()]
Path('C:/RemmieTests/upgrade-settings-before.json').write_text(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in files}))
'@
        $settings=Join-Path $data 'app.local\settings.local.json'
        $oldSettingsHash=(Get-FileHash $settings -Algorithm SHA256).Hash
        $oldUiHash=(Get-FileHash (Join-Path $data 'app.local\ui.local.json') -Algorithm SHA256).Hash
        New-NetFirewallRule -Name RemmieHost-Tailscale-HTTPS -DisplayName 'Remmie test tailnet HTTPS' -Direction Inbound -Action Allow -Program (Join-Path $root 'caddy.exe') -Protocol TCP -LocalPort 443 -LocalAddress '100.64.0.1' | Out-Null
        New-NetFirewallRule -Name RemmieHost-Tailscale-WebRTC -DisplayName 'Remmie test tailnet UDP' -Direction Inbound -Action Allow -Program (Join-Path $root 'runtime\python.exe') -Protocol UDP -LocalPort '1024-65535' -LocalAddress '100.64.0.1' | Out-Null
        New-NetFirewallRule -Name RemmieInstallerTest-Unrelated -DisplayName 'Unrelated disposable test rule' -Direction Inbound -Action Block -Protocol TCP -LocalPort 63429 | Out-Null
        if(Test-Path 'C:\RemmieTests\major-update-envelope.json'){
            & 'C:\RemmieTests\Test-MajorUpdater.ps1' -ExpectedVersion $expectedVersion
            Check ((Get-Content 'C:\RemmieTests\major-upgrade-result.json' -Raw | ConvertFrom-Json).passed -eq $true) 'real 0.9 updater detects, notifies, downloads, verifies and hands off the changed 1.0 installer using isolated HTTPS and the unchanged publisher key'
        }else{Run-Setup $Installer '/S'}
        Check ((Get-Content (Join-Path $root 'VERSION') -Raw).Trim() -eq $expectedVersion) 'previous published release upgrades in place to the current launch version'
        Check ((Get-FileHash $settings -Algorithm SHA256).Hash -eq $oldSettingsHash) 'upgrade preserves the existing server and password verifier byte-for-byte'
        Check ((Get-FileHash (Join-Path $data 'app.local\ui.local.json') -Algorithm SHA256).Hash -eq $oldUiHash) 'upgrade preserves the existing presentation preferences'
        Python @'
import hashlib,json
from pathlib import Path
from remmie.host_control import Control
control=Control(Path.cwd());before=json.loads(Path('C:/RemmieTests/upgrade-settings-before.json').read_text())
for name,digest in before.items():assert hashlib.sha256((control.config_path.parent/name).read_bytes()).hexdigest()==digest,name
value=control.configuration();assert value['network']['mode']=='both' and not value['input']['mouse'] and not value['input']['immersive_keyboard'] and value['sound']['bitrate_kbps']==256
'@
        Check $true 'upgrade preserves every settings sidecar, explicit network mode and custom input/audio defaults'
        Check ((Get-Content (Join-Path $data 'app.local\desired.local.json') -Raw | ConvertFrom-Json).sharing -eq $false) 'upgrade preserves deliberately stopped sharing'
        $tailRules=Get-NetFirewallRule -Name RemmieHost-Tailscale-HTTPS,RemmieHost-Tailscale-WebRTC
        $tailAddresses=@($tailRules | Get-NetFirewallAddressFilter | ForEach-Object {[string]$_.LocalAddress})
        Check ($tailAddresses.Count -eq 2 -and @($tailAddresses | Where-Object {$_ -ne '100.64.0.1'}).Count -eq 0) 'upgrade retains both pre-existing Tailscale address scopes'
        Run-Setup (Join-Path $root 'Uninstall.exe') '/S /REMOVESTATE=1'
        Check (-not (Get-NetFirewallRule -Name RemmieHost-HTTPS,RemmieHost-WebRTC,RemmieHost-LocalRelay-HTTPS,RemmieHost-Tailscale-HTTPS,RemmieHost-Tailscale-WebRTC -ErrorAction SilentlyContinue)) 'updated uninstaller removes every owned rule including retained Tailscale rules'
        Check ([bool](Get-NetFirewallRule -Name RemmieInstallerTest-Unrelated -ErrorAction SilentlyContinue)) 'uninstall preserves unrelated firewall rules'
        Remove-NetFirewallRule -Name RemmieInstallerTest-Unrelated
    }
    $report.passed=$true
} catch {
    $report.error=$_.Exception.Message
} finally {
    $report.finishedAt=[DateTime]::UtcNow.ToString('o');Save-Report
}

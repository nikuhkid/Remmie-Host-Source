"""Generate generic release feature metadata, never copy installed configuration."""
import json,sys
from datetime import datetime
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from remmie.profiles import PROFILES
release=json.loads((root/'release.json').read_text('utf-8-sig'))
metadata={'patch':'release-'+release['version'],'baseInstaller':release['version'],
    'sourceCommit':release['sourceCommit'],'releaseBundle':True,'localRelayEnabled':True,
    'features':{'hostTray':True,'hostUx':True,'desktopAudio':'Opus',
        'directText':True,'mobileGestures':True,'relativeCursor':True,
        'localRelay':True,'tailscaleModes':True,'automaticClipboard':True,
        'reliableFileChannel':True,'fileModes':['general','office'],
        'fileProtocolMaximumBytes':2**53-1,'majorHostInterface':True,
        'sessionControlGate':True,'firstRunPasswordDialog':True,
        'componentLicenceCatalogue':True,'automaticUpdateIntervalSeconds':86400,
        'visibleUpdateInstallation':True,'reopenHostAfterUpdate':True},
    'profileFallbackTest':{'routes':{name:list(p['routes']) for name,p in PROFILES.items()},
        'automaticSustainedPerformance':True,'automaticBandwidthBudget':True,
        'vp8ManualOnly':True,'installerRebuilt':True},
    'freshInstallSharing':False,'configurationIncluded':False,
    'requiresPasswordBeforeStart':True,'lanHttpsWithoutDns':True}
if (root/'update-channel.json').is_file():
    from remmie.updates import channel
    channel(root)
    sequence=int(datetime.fromisoformat(release['builtAt'].replace('Z','+00:00')).strftime('%Y%m%d%H%M%S'))
    (root/'update-build.json').write_text(json.dumps({'format':1,'sequence':sequence,'display_version':release['version']},indent=2)+'\n',encoding='utf-8')
    metadata['features']['privateUpdates']=True
    metadata['updateSequence']=sequence
(root/'runtime-update.json').write_text(json.dumps(metadata,indent=2)+'\n',encoding='utf-8')
print('Generic release metadata generated; no installed state copied.')

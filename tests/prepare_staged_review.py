"""Package the isolated candidate and update only the approved local vault notes."""
import difflib
import hashlib
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
import os

ROOT=Path(__file__).resolve().parents[1]
VAULT=Path(os.environ['REMMIE_REVIEW_VAULT']).resolve(strict=True)
TITLE='Remmie - Staged AV1 and Network Bandwidth'
EVIDENCE=VAULT/'Evidence/Remmie/2026-11-25/Staged AV1 and Bandwidth'
now=datetime.now(timezone.utc).isoformat()
baseline=json.loads((ROOT/'evidence/baseline.json').read_text(encoding='utf-8-sig'))
native=json.loads((ROOT/'evidence/av1-nvenc-configuration.json').read_text())
python=json.loads((ROOT/'evidence/python-checks.json').read_text())
javascript=json.loads((ROOT/'evidence/javascript-checks.json').read_text(encoding='utf-8-sig'))
browsers=[json.loads((ROOT/'evidence'/name).read_text()) for name in ('browser-checks.json','browser-turn-checks.json')]
assert python['success'] and python['failures']==python['errors']==python['skipped']==0
assert all(item['exitCode']==0 for item in javascript)
assert len(native)==10 and all(item['ok'] and item['decoded']==3 for item in native)
assert all(len(item['checks'])==6 and item['ownedBrowserClosed'] and 'failure' not in item for item in browsers)
assert browsers[1]['mediaStats']['localCandidateType']=='relay'
installed=Path(baseline['installedRoot'])
changed_installed=[]
for item in baseline['files']:
    if hashlib.sha256((installed/item['path']).read_bytes()).hexdigest()!=item['sha256']:
        changed_installed.append(item['path'])
assert not changed_installed,changed_installed

patch=[];changed=[]
for directory in ('remmie','viewer','tests'):
    original_root=installed if directory!='tests' else Path(baseline['testSource'])
    for path in sorted((ROOT/directory).iterdir()):
        if not path.is_file() or path.suffix not in ('.py','.js','.mjs','.html','.css','.ps1'):continue
        relative=path.relative_to(ROOT).as_posix();original=original_root/relative
        previous=original.read_bytes() if original.exists() else b''
        data=path.read_bytes()
        if previous==data:continue
        changed.append({'path':relative,'sha256':hashlib.sha256(data).hexdigest(),
                        'baselineSHA256':hashlib.sha256(previous).hexdigest() if original.exists() else None})
        patch.extend(difflib.unified_diff(previous.decode('utf-8-sig').splitlines(keepends=True),
            data.decode('utf-8-sig').splitlines(keepends=True),fromfile='a/'+relative,tofile='b/'+relative))
(ROOT/'evidence/candidate.patch').write_text(''.join(patch),encoding='utf-8')
validation={'observedUTC':now,'status':'isolated-built-tested-not-installed-not-published',
    'baselineObservedUTC':baseline['createdUTC'],'python':python,
    'javascriptScripts':len(javascript),'javascriptPassLines':sum(x['output'].count('PASS ') for x in javascript),
    'nativeConfigurations':len(native),'nativeDecodedFrames':sum(x['decoded'] for x in native),
    'browserChecks':sum(len(x['checks']) for x in browsers),'installedChanged':changed_installed,
    'productionFiles':[x['path'] for x in changed if not x['path'].startswith('tests/')],
    'wanAcceptance':False,'sustained60FPSProven':False,'qualityFixProven':False,
    'bandwidthBudgetAutomaticallyApplied':False,'sourceFiles':changed}
(ROOT/'evidence/validation.json').write_text(json.dumps(validation,indent=2),encoding='utf-8')

note=f'''---
created: 2026-11-25
updated: 2026-11-25
status: isolated-built-tested-not-installed-not-published
tags: [remmie, av1, capabilities, bandwidth, candidate]
---

# {TITLE}

## Scope and decision

The 25 November review covers the isolated AV1 candidate and measures **network bandwidth** separately from the decoder bitrate limit. Publication and installed-host activation are outside this approval. File transfer remains assessment-only; the packet-pacing experiment remains separate.

The candidate is at `{ROOT}`. It was copied from the installed Python/viewer sources, not an older repair checkout; tests were copied from the automatic-connection source snapshot. The baseline was observed at `{baseline['createdUTC']}`. Final validation was recorded at `{now}`; these are snapshot/validation observations, not publication or installation times.

The baseline direct VP9 measurement was 1080p, 33.2 decoded FPS, 0.990 Mbps video, a 1.595 Mbps host target, 5/11 ms RTT, zero reported packet loss, two freezes, 68.4 ms video buffering and 76.7 ms audio buffering. The viewer showed pixelation, distortion and noticeable delay. A separate HTTPS test reported 104.61 Mbps host→viewer and 118.07 Mbps viewer→host. The HTTP result does not prove UDP capacity or explain the cause of the poor picture. This candidate is not recorded as a repair for those symptoms.

## Staged behaviour

1. **How big:** probe available frame sizes at a common cadence and reference encoding rate, within owner limits and the implemented AV1 envelope (at most 1080p).
2. **How smooth:** probe FPS at each confirmed size, up to the owner's ceiling and the implemented 60 FPS maximum. Keep the actual working combinations; 1080p30 plus 720p60 must never become an assumed 1080p60.
3. **How much bandwidth:** after an authenticated WebRTC connection exists, an explicit **Measure WebRTC bandwidth** action measures host→viewer throughput over that peer's reliable data channel. It works with direct or TURN/TCP media and does not use the Worker/HTTP speed-test endpoints.

The browser capability API still requires full codec/width/height/FPS/bitrate configurations. The first two stages use a reference encoding bitrate (at most 4 Mbps and within the owner ceiling); this is not a network measurement. A selected, tested size/FPS tuple is supplied to the host and validated against the AV1 receive level. A 720p60 tuple can use level 4.0 without granting an untested 1080p60 stream. Automatic codec selection uses the requested geometry when evaluating that level. Manual AV1 size/FPS changes prepare a replacement stream, preserving the existing warm-handover mechanism.

Missing, failed or timed-out capability queries remain **unknown**, distinct from explicit unsupported results. Unknown answers use the compatibility path. Probe work is bounded to 1.5 seconds; one hung request stops additional queries. Predictions are cached in memory on the page, with a shorter cache for unknown answers. There is no persistent capability or credential storage.

## Network measurement bounds

- Opt-in only; no automatic bulk transfer during startup or reconnection.
- At most 5 seconds sending and 64 MiB of dummy payload, with an 8-second client completion deadline covering channel startup/drain.
- 16 KiB chunks; 128 KiB reported-channel high-water mark plus a **1 MiB receiver-acknowledged outstanding-data window**. The latter also bounds queuing hidden behind the library's reported buffer. Receiver acknowledgements are cumulative, checked and emitted every 64 KiB.
- One active run per host, a 15-second cooldown, active/authenticated-owner checks, secure-desktop refusal, cancellation and shutdown cleanup. A run cannot overlap the existing HTTP test or a new codec handover.
- Video/audio stay active. A diagnostic transfer can affect responsiveness; this is stated in the viewer.
- Result means **reliable WebRTC data-channel payload throughput under current media load**. It is not maximum ISP speed, raw UDP capacity, guaranteed sustainable video bitrate or input-to-screen latency.

The displayed provisional video budget uses 70% of measured goodput minus 0.5 Mbps, capped by owner/current codec limits. This is a conservative, unvalidated heuristic. The browser's decoder prediction is queried separately at that budget. **The budget is reported, not automatically applied.** Existing REMB feedback/adaptation remains authoritative and can still lower the live video target. No bandwidth floor or VP9 encoder-rebuild correction was added.

## AV1 rate/level results

The earlier recorded Invalid Level error did not reproduce in the current isolated configuration probe. The existing NVENC options opened and generated frames at all ten tested rates, and software AV1 decoding recovered all 30 generated frames.

| Confirmed new configuration | Main-tier level | Candidate ceiling before owner limit |
| --- | --- | --- |
| 720p30 | 3.1 | 10 Mbps |
| 1080p30 | 4.0 | 12 Mbps |
| 1080p60 | 4.1 | 20 Mbps |
| 720p60 | 4.0 | 12 Mbps |

These are permitted encoder ceilings, not promised payload rates or proof of sustained performance. Cached/legacy viewers without the new selected-tuple payload retain the earlier 4/8/12 Mbps bounds. Smaller-frame compression limits and owner ceilings still apply. AV1 format/GPU maximums are not inferred from these implemented limits.

## Validation and limits

| Evidence | Result and boundary |
| --- | --- |
| Python | {python['tests']} focused tests pass, zero failures/errors/skips; includes real offer-handler tuple rejection, legacy rate bounds, receiver-ack window bounds, busy/cancel/auth checks and existing startup/handover/mode regressions. |
| JavaScript | {len(javascript)} scripts pass, {validation['javascriptPassLines']} PASS lines. Includes staged matrix/unknown/cache handling, same-peer measurement validation/cancel and existing recovery/input/mobile/metrics checks. PASS lines are assertions/groups, not separate browser runs. |
| Native AV1 | Ten generated-frame NVENC configurations encode and software-decode successfully; three frames per configuration. This is not a quality or sustained-bitrate benchmark. |
| Actual browser, direct | Six checks pass: generated NVENC AV1 decoding with a 1080p60 ceiling and 20 Mbps permitted target, bandwidth transfer plus advancing video/decoded audio/recorded input, cancel, mixed matrix, 720p60 handover and no page errors. |
| Actual browser, TURN/TCP | The same six checks pass with a fresh loopback-only Pion relay. The selected browser candidate is verified as relay. Startup is direct to the disposable loopback host; this does not test the public Worker or automatic connection fallback. |
| Installed baseline | All recorded installed Python/viewer hashes remain unchanged. No live host/watcher/broker/GUI stop or restart was performed. |

Browser capability predictions were controlled in the fixtures; actual encoding, browser decoding, audio counters and transport were real. Media was generated in RAM and input was recorded by a fake device; no desktop capture, WASAPI recording or native Windows input injection was used. Local goodput is fixture evidence, not a new measurement of a remote connection. A 60 FPS configured ceiling is not proof of sustained 60 FPS.

One earlier direct browser retest timed out during startup; the next direct run completed, but the transient cause was not established. Earlier fixture mistakes (wrong generated-audio capture contract and stale references to an unbundled transport module) were corrected before the final runs. The existing peer-close watchdog was observed aborting only the disposable peer's stalled UDP close. None of these observations is described as a repaired production failure. Remote startup reliability, actual browser predictions, visible detail, audio listening, latency, long runs and real-network acceptance remain open.

The Windows sandbox blocked the async loop's local sockets. Identified test processes alone were stopped and the approved tests reran with loopback access. Owned headless browser roots and the disposable relay were closed; no personal browser was targeted. The old installation, network settings, certificates, password, installer, public Pages assets and private GitHub repository are unchanged.

## Evidence and source

[[Evidence/Remmie/2026-11-25/Staged AV1 and Bandwidth/README]] links the native, Python, JavaScript, direct/TURN browser and installed-baseline records. The local review bundle contains complete candidate Python/viewer/test files and the exact patch; it is source for review, not an installer or an activated release.

- [MediaCapabilities required configuration fields](https://www.w3.org/TR/media-capabilities/#videoconfiguration).
- [AV1 RTP level negotiation](https://aomediacodec.github.io/av1-rtp-spec/#sdp-parameters).
- [AV1 level limits](https://github.com/AOMediaCodec/av1-spec/blob/master/annex.a.levels.md).
- [[Remmie - Codec Pipeline and Pipe Availability]] records the earlier installed limits.
- [[Remmie - Packet Pacing Experiment]] remains a separate, inactive experiment.
'''
(ROOT/'evidence/staged-av1-and-network-bandwidth.md').write_text(note,encoding='utf-8')
EVIDENCE.mkdir(parents=True,exist_ok=True)
for name in ('av1-nvenc-configuration.json','python-checks.json','python-checks.log','javascript-checks.json',
             'browser-checks.json','browser-turn-checks.json','validation.json'):
    (EVIDENCE/name).write_bytes((ROOT/'evidence'/name).read_bytes())
(VAULT/'Project'/f'{TITLE}.md').write_text(note,encoding='utf-8')
(EVIDENCE/'README.md').write_text(f'''# Staged AV1 and bandwidth evidence — 25 November 2026

Status: isolated candidate only. [[{TITLE}]] is the maintained narrative.

- `validation.json`: source hashes, installed-baseline comparison and test summary.
- `python-checks.json` / `.log`: focused regression results and expected refusal cases.
- `javascript-checks.json`: complete outputs for eleven scripts.
- `av1-nvenc-configuration.json`: ten generated-frame encode/decode configuration probes.
- `browser-checks.json`: final direct loopback result.
- `browser-turn-checks.json`: final TURN/TCP loopback result, selected relay candidate verified.

Browser predictions were controlled; real media/transport used synthetic content. No WAN performance or sustained 60 FPS claim. Full patch and source snapshot remain at `{ROOT}`. Nothing has been published, installed or activated.
''',encoding='utf-8')

for filename,heading,section in (
    ('Remmie - Current State.md','# Remmie - Current State',f'''## Prepared candidate — 25 November 2026

[[{TITLE}]] records the isolated build and test covering resolution first, FPS per working resolution, then an opt-in real WebRTC data-channel bandwidth measurement. The decoder capability query does not measure bandwidth. Confirmed new AV1 tuples permit up to 1080p60/20 Mbps within owner limits; legacy clients retain conservative bounds. The measured-budget recommendation is **not applied automatically** and this is not a demonstrated fix for VP9 pixelation or latency.

Validation: {python['tests']} Python tests, eleven JavaScript scripts, ten native AV1 encode/decode configurations and six real-browser checks on each of direct and loopback TURN/TCP. These are isolated/generated-media checks, with actual remote quality/startup/performance acceptance still pending. The source snapshot is compared with the installed baseline, whose hashes remain unchanged. **Not published, installed, restarted or activated.** The installed/current history below remains authoritative for live behaviour.

'''),
    ('Remmie - Changes and Decisions Timeline.md','# Remmie - Changes and Decisions Timeline',f'''## 25 November 2026 — staged AV1 and bandwidth candidate only

The baseline included a poor-quality direct VP9 measurement and a separate 104.61/118.07 Mbps HTTP throughput result. The isolated candidate probes size, cadence and **network bandwidth** separately. Publication/live activation were excluded. [[{TITLE}]] records the implementation, current NVENC observations and evidence boundaries.

The isolated candidate is built and tested. Final validation observation: `{now}`; this is not a deployment time. No installed host, viewer, watcher, broker, GUI, network/certificate policy, installer, public repository or private remote repository was changed. Browser fixture predictions were controlled and media generated; real WAN acceptance and the original quality/latency diagnosis remain open.

''')):
    target=VAULT/'Project'/filename;raw=target.read_bytes()
    backup=ROOT/'evidence'/'vault-before'/filename;backup.parent.mkdir(parents=True,exist_ok=True)
    if not backup.exists():backup.write_bytes(raw)
    newline='\r\n' if b'\r\n' in raw else '\n'
    text=raw.decode('utf-8-sig')
    marker=heading+newline
    assert marker in text and section.splitlines()[0] not in text
    text=text.replace(marker,marker+newline+section.replace('\n',newline),1)
    import re
    text=re.sub(r'(?m)^updated: \d{4}-\d{2}-\d{2}', 'updated: 2026-11-25',text,count=1)
    if filename.endswith('Timeline.md'):
        text=text.replace('status: reconciled-through-2026-11-17-evening','status: reconciled-through-2026-11-25-candidate',1)
    target.write_bytes(text.encode('utf-8'))

output=ROOT/'evidence/outputs'/'Remmie Staged AV1 Probe'
output.mkdir(parents=True,exist_ok=True)
archive=output/'Remmie-staged-AV1-probe-candidate.zip'
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as bundle:
    for directory in ('remmie','viewer','tests','docs'):
        for path in sorted((ROOT/directory).iterdir()):
            if path.is_file():bundle.write(path,path.relative_to(ROOT).as_posix())
    for path in sorted((ROOT/'evidence').iterdir()):
        if path.is_file():bundle.write(path,path.relative_to(ROOT).as_posix())
    bundle.write(ROOT/'requirements.txt','requirements.txt')
(output/'validation.json').write_bytes((ROOT/'evidence/validation.json').read_bytes())
print(json.dumps({'note':str(VAULT/'Project'/f'{TITLE}.md'),'evidence':str(EVIDENCE),
                  'archive':str(archive),'archiveBytes':archive.stat().st_size,
                  'productionChanged':len(validation['productionFiles']),'installedChanged':changed_installed},indent=2))

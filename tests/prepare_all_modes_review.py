"""Create the approved local review bundle and update the maintained vault."""
import ast,difflib,hashlib,json,re,zipfile
from datetime import datetime,timezone
from pathlib import Path
import os
ROOT=Path(__file__).resolve().parents[1]
VAULT=Path(os.environ['REMMIE_REVIEW_VAULT']).resolve(strict=True)
TITLE='Remmie - All Modes and Relay Files'
EV=VAULT/'Evidence/Remmie/2026-11-25/All Modes and Relay Files'
now=datetime.now(timezone.utc).isoformat()
baseline=json.loads((ROOT/'evidence/baseline.json').read_text(encoding='utf-8-sig'))
py=json.loads((ROOT/'evidence/python-checks.json').read_text())
js=json.loads((ROOT/'evidence/javascript-checks.json').read_text(encoding='utf-8-sig'))
browsers=[json.loads((ROOT/'evidence'/name).read_text()) for name in ('all-modes-direct.json','all-modes-turn.json')]
assert py['success'] and not (py['failures'] or py['errors'] or py['skipped'])
assert all(x['exitCode']==0 for x in js)
assert all(len(x['checks'])==19 and x['ownedProcessesClosed'] and not x.get('pageFailure') for x in browsers)
assert browsers[1]['transportStats']['candidateType']=='relay'
installed=Path(baseline['installedRoot'])
for item in baseline['files']:
    assert hashlib.sha256((installed/item['path']).read_bytes()).hexdigest()==item['sha256'],item['path']
integrity=[]
for folder in sorted((ROOT/'evidence/browser').iterdir()):
    if not folder.is_dir() or not folder.name.startswith('remmie-modes-'):continue
    pairs=[(folder/'files/upload-source.bin',folder/'inbox/upload-source.bin'),
           (folder/'files/remote-source.bin',folder/'downloads/remote-source.bin')]
    if not all(a.is_file() and b.is_file() for a,b in pairs):continue
    for a,b in pairs:
        with a.open('rb') as f:expected=hashlib.file_digest(f,'sha256').hexdigest()
        with b.open('rb') as f:actual=hashlib.file_digest(f,'sha256').hexdigest()
        assert expected==actual and a.stat().st_size==b.stat().st_size
        integrity.append({'fixture':folder.name,'file':a.name,'bytes':a.stat().st_size,'sha256':actual,'identical':True})
assert len(integrity)>=4
(ROOT/'evidence/file-integrity.json').write_text(json.dumps(integrity,indent=2))
changes=[];patch=[]
for directory in ('remmie','viewer','tests'):
    original_root=installed if directory!='tests' else Path(baseline['testSource'])
    for path in sorted((ROOT/directory).iterdir()):
        if not path.is_file() or path.suffix not in ('.py','.js','.mjs','.html','.css','.ps1'):continue
        if path.suffix=='.py':ast.parse(path.read_text(encoding='utf-8-sig'),filename=str(path))
        rel=path.relative_to(ROOT).as_posix();old=original_root/rel;before=old.read_bytes() if old.exists() else b'';after=path.read_bytes()
        if before==after:continue
        changes.append({'path':rel,'sha256':hashlib.sha256(after).hexdigest(),
                        'baselineSHA256':hashlib.sha256(before).hexdigest() if old.exists() else None})
        patch.extend(difflib.unified_diff(before.decode('utf-8-sig').splitlines(keepends=True),after.decode('utf-8-sig').splitlines(keepends=True),fromfile='a/'+rel,tofile='b/'+rel))
(ROOT/'evidence/candidate.patch').write_text(''.join(patch),encoding='utf-8')
summary={'observedUTC':now,'status':'built-tested-not-published-not-installed','pythonTests':py['tests'],
         'javascriptScripts':len(js),'javascriptPassLines':sum(x['output'].count('PASS ') for x in js),
         'browserCodecModeCombinations':32,'browserChecks':38,'fileIntegrityRecords':len(integrity),
         'productionFiles':[x['path'] for x in changes if not x['path'].startswith('tests/')],
         'installedChanged':[],'fileMaxProtocolBytes':2**53-1,'sourceFiles':changes,
         'wanAcceptance':False,'fullMaximumSizeTransferTested':False,'bandwidthBudgetApplied':False}
(ROOT/'evidence/validation.json').write_text(json.dumps(summary,indent=2))
note=f'''---
created: 2026-11-25
updated: 2026-11-25
status: built-tested-not-published-not-installed
tags: [remmie, modes, codecs, files, clipboard, relay]
---

# {TITLE}

## Decision and state

The staged negotiation rules cover **AV1, H264, VP8 and VP9 across all four modes**. The targets are 30 FPS in Office, the same maximum file size in General and Office, no file transfers in Gaming and Media, and TURN/TCP file and clipboard access without repeated activation. The plan also specifies automatic General/Office file availability and automatic bidirectional text sync in every mode across reconnects and codec/mode handovers.

The candidate is `{ROOT}`, based on the earlier [[Remmie - Staged AV1 and Network Bandwidth]] candidate. The latter is now historical preparation, not the full implementation scope. The maintained record is this vault. Observation `{now}` is a validation/packaging time, not a deployment time. **No public/private GitHub upload, installed-host write, live restart, GUI refresh, installer rebuild, router/firewall change, certificate change or clipboard write on the host was performed.**

## Mode rules

| Mode | FPS | Automatic video preference, with compatibility fallback | Files | Text clipboard |
| --- | --- | --- | --- | --- |
| General | 30 default, within owner limits | VP9 | Allowed; shared maximum with Office | Automatic bidirectional |
| Office | **30 ceiling**, also enforced against a manual 60 FPS request | VP9; sharp scaling retained | Allowed; shared maximum with General | Automatic bidirectional |
| Gaming | 60 default, within owner limits | Hardware H264; existing fallbacks retained | **Blocked by host and viewer** | Automatic bidirectional |
| Media | 60 default, within owner limits | AV1 when the requested size/cadence can be preserved; existing fallbacks retained | **Blocked by host and viewer** | Automatic bidirectional |

Manual video choices and owner permission/geometry/bitrate limits remain authoritative, with Office's explicit 30 FPS ceiling. Existing Opus mode tuning remains: General/Office 192 kbps/20 ms, Gaming 192 kbps/10 ms low-delay, Media 256 kbps/20 ms, subject to the existing owner opt-out. No new audio codec was added. General/Office retain their existing 20 Mbps file pacing budget within owner limits; removing the *size* cap is not removal of the transfer-rate ceiling.

## Shared video probing and bandwidth

One implementation probes resolution first and FPS at working resolutions for all four codecs. It caches per-codec predictions and retains real combinations. Automatic mode selection first prefers confirmed codecs that can preserve the requested size/FPS, then applies the mode's codec ordering. Unknown predictions retain compatibility fallbacks; explicit unsupported answers do not become confirmed support. AV1 retains its receive-level-specific checks; other codecs retain their existing RTP profiles and encoder backends. Implemented probe bounds are at most 1080p for AV1 and 4K for the other video codecs, within owner limits and the existing 60 FPS ceiling.

Every capability query still supplies a complete codec/size/FPS/reference-bitrate configuration. **It does not measure network capacity.** The inherited opt-in WebRTC bandwidth test is codec-independent and works with direct or TURN/TCP media. Its decoder prediction at the proposed budget now uses the active codec rather than always AV1. The provisional bandwidth budget remains **advisory, not automatically applied**. The existing receiver feedback can still reduce the video target; VP9 bitrate-triggered encoder rebuilds and the reported poor-quality/latency issue are not claimed fixed.

## Files over direct and TURN/TCP

New viewers use a separate reliable, ordered WebRTC file channel on the authenticated existing peer for upload, remote selection and download. No file contents pass through the Cloudflare startup Worker. There is no relay-specific enable switch, new incoming port or client program to install. Owner upload/download permissions remain enforced.

Both directions stream in 16 KiB chunks with explicit offsets and receiver/disk-write acknowledgements, so an entire file is never accumulated in application RAM. A streaming SHA-256 is compared end-to-end. Uploads stay in a private `.part` file, are flushed, and are published under a unique filename only after size/hash verification. Cancel, disconnect, invalid offsets/names and hash mismatch release the operation and clean partial uploads. Remote file selection uses the existing picker. Downloads check source size/mtime before and after reading and verify the received SHA-256 before final destination completion.

Gaming/Media are checked at both the viewer and host, including old HTTP file endpoints and browser-download grants, not merely hidden buttons. Returning to General/Office makes files available automatically, subject to owner permissions. The shared transfer-task slot prevents a codec/mode handover from interrupting an active transfer; normal cancel remains available.

### Largest practical size

The new default removes the application’s 16 GiB cap. The protocol supports exact browser byte counts up to **`2^53 - 1` bytes**. Actual usable size is the minimum of destination free space, filesystem limits, browser capability/quota and owner policy. This is not a promise that any device can save a multi-petabyte file.

The host app adds **Use largest supported file size**, on by default. Turning it off retains the existing custom MiB cap. The new flag is stored in a separate `files-...json` sidecar; it is excluded from the legacy base and advanced files. The actual installed older configuration reader successfully read newly saved disposable settings. Older recovery code therefore remains usable, with its original file limit when it is the fallback.

Downloads prefer Save File Picker while its click activation is valid. If unavailable/denied, they stream into origin-private browser disk storage (OPFS), then hand a disk-backed File to the browser download manager. OPFS quota can be smaller than free filesystem space and staging can require an additional disk copy. The viewer labels browser handoff separately from a proven completed save. Completed OPFS staging is eligible for cleanup after seven days on a subsequent download; active/incomplete staging is not guessed to be safe to delete. Browser/file permissions and managed download restrictions cannot be bypassed. Arbitrarily large transfers were **not** physically benchmarked.

## Clipboard activation

The viewer attempts clipboard access automatically when sharing connects, restarts sync after codec/mode handover, retries on focus and backs off transient access failures. The fallback Allow clipboard button remains for browsers requiring a user gesture or permission grant. A permission denial is still respected; the update removes Remmie's repeated manual activation requirement rather than bypassing the browser. Existing 8 KiB text limits and protection of image/file clipboard contents remain.

## Validation and boundaries

- **{py['tests']} Python tests pass**, zero errors/failures/skips. Coverage includes mode gates, Office's manual-request cap, hashes, cancellation/partial cleanup, offset/backpressure checks, filenames, >16 GiB metadata acceptance and the safe-integer boundary, old HTTP gate checks, settings migration and the installed legacy reader, plus existing host/startup/codec regressions.
- **{len(js)} JavaScript scripts pass**, {summary['javascriptPassLines']} PASS lines/groups. Coverage includes all-codec probing/cache isolation, SHA-256 padding/chunk boundaries, legacy-host client gating, automatic clipboard retry and prepared-writer cleanup if the peer closes.
- **32 actual browser codec/mode combinations pass**: all four codecs × four modes on both direct loopback and loopback TURN/TCP. Each receives a decoded replacement with the expected FPS ceiling, correct file gate and automatic clipboard polling.
- **38 browser check groups pass** across the two transport fixtures, including bidirectional text changes without clicking Allow, uploaded/downloaded 2 MiB files with matching physical SHA-256, OPFS/browser download handoff and Office availability. TURN's selected candidate is verified as `relay`.
- Native MediaCapabilities predictions at 640×360/60/4 Mbps were also queried and recorded for each codec on this local browser. The matrix itself uses controlled predictions to exercise the selection logic; it is not universal device support evidence.
- All media/audio was generated, all input and clipboard devices were fake, and all transferred files belonged to the fixture. The browser-download files were physically read back and compared. No real clipboard, game input or desktop capture was used.
- These are functional checks at 640×360 and configured FPS ceilings, not proof of sustained 1080p/60, visible quality, perceptual audio quality, input-to-screen delay or performance on a remote network. The public Worker/automatic connection fallback was not exercised; fixture startup is direct to loopback while the TURN media leg is real.

Initial fixture failures were diagnosed: form submission could precede module loading, and the mock's empty readText-only clipboard was intentionally treated as possibly non-text by the existing preservation rule. The fixture now waits for complete page load and models plain-text clipboard types. These are not reported as production networking failures repaired by this patch. Existing disposable-peer close-watchdog aborts were observed during cleanup. Owned browser/relay processes are closed and temporary fixture data is removed after integrity records are saved.

## Source and evidence

[[Evidence/Remmie/2026-11-25/All Modes and Relay Files/README]] links full validation, Python/JavaScript outputs, browser matrices, physical file hashes, installed-baseline comparison and source hashes. Complete code and the exact patch are in the local review ZIP, not in the public viewer repository. Publication/guarded activation and real-client acceptance remain separate steps.

- [MediaCapabilities configuration](https://www.w3.org/TR/media-capabilities/#videoconfiguration).
- [File System Access and browser permission requirements](https://developer.chrome.com/docs/capabilities/web-apis/file-system-access).
- [[Remmie - Staged AV1 and Network Bandwidth]] records the preceding AV1-only candidate.
'''
(ROOT/'evidence/all-modes-and-relay-files.md').write_text(note,encoding='utf-8')
EV.mkdir(parents=True,exist_ok=True)
for name in ('python-checks.json','python-checks.log','javascript-checks.json','all-modes-direct.json','all-modes-turn.json','file-integrity.json','validation.json'):
    (EV/name).write_bytes((ROOT/'evidence'/name).read_bytes())
(EV/'README.md').write_text(f'# All modes and relay files — evidence\n\n[[{TITLE}]] is the maintained narrative. Candidate only; not installed/published.\n\nPython/JavaScript checks, direct/TURN matrices, physical file-integrity records and the source/installed-baseline hashes are in the adjacent JSON/log files. Full source and patch: `{ROOT}`.\n',encoding='utf-8')
(VAULT/'Project'/f'{TITLE}.md').write_text(note,encoding='utf-8')
sections=[('Remmie - Current State.md','# Remmie - Current State',f'''## Prepared all-codec/mode and relay-file candidate — 25 November 2026

[[{TITLE}]] supersedes the earlier AV1-only candidate. Shared resolution/FPS probing now serves AV1/H264/VP8/VP9 in every mode. Office has a host-enforced 30 FPS ceiling. General/Office share the largest supported file-size setting; Gaming/Media reject transfers at the host and viewer. Authenticated reliable WebRTC file transfers and automatic bidirectional text sync work in the direct and TURN/TCP fixtures. Browser permissions, filesystem space and OPFS quota still apply. The measured bandwidth budget remains advisory.

Validation: {py['tests']} Python tests, twelve JavaScript scripts and all 32 codec/mode/transport combinations; physical upload/download hashes match. The host's installed source hashes remain unchanged. **Source candidate only: no publication, installation or restart.** Real-network quality/performance acceptance remains pending.

'''),('Remmie - Changes and Decisions Timeline.md','# Remmie - Changes and Decisions Timeline',f'''## 25 November 2026 — all codecs/modes, relay files and automatic clipboard

The review covers extending the staged AV1 work to all codecs/modes, Office at 30 FPS, equal maximum practical file sizes for General/Office, and file blocking in Gaming/Media. The plan also specifies automatic TURN file availability and bidirectional clipboard sync across reconnects and mode/codec changes. [[{TITLE}]] records the built/tested candidate and limits.

Validation observation: `{now}`; this is not a deployment time. All 32 codec/mode combinations across direct and loopback TURN/TCP pass functional checks, including verified temporary-file transfers and a mocked clipboard. No public/private upload, installed change or live restart occurred. The earlier AV1-only candidate remains dated history.

'''),('Remmie - Staged AV1 and Network Bandwidth.md','# Remmie - Staged AV1 and Network Bandwidth',f'''## Superseded candidate scope — 25 November 2026

[[{TITLE}]] records the subsequent shared implementation for AV1/H264/VP8/VP9 and all four modes, plus the requested file policy and automatic TURN file/clipboard behaviour. Both phases remain isolated candidates, not live updates. The AV1-only record below describes its earlier preparation boundary.

''')]
for filename,heading,section in sections:
    target=VAULT/'Project'/filename;raw=target.read_bytes();nl='\r\n' if b'\r\n' in raw else '\n';text=raw.decode('utf-8-sig')
    assert section.splitlines()[0] not in text and heading+nl in text
    backup=ROOT/'evidence/vault-before'/filename;backup.parent.mkdir(parents=True,exist_ok=True);backup.write_bytes(raw)
    text=text.replace(heading+nl,heading+nl+nl+section.replace('\n',nl),1)
    target.write_bytes(text.encode('utf-8'))
output=ROOT/'evidence/outputs/Remmie All Modes and Relay Files';output.mkdir(parents=True,exist_ok=True)
archive=output/'Remmie-all-modes-and-relay-files-candidate.zip'
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
    for directory in ('remmie','viewer','tests','docs','evidence'):
        for path in sorted((ROOT/directory).iterdir()):
            if path.is_file():z.write(path,path.relative_to(ROOT).as_posix())
    z.write(ROOT/'requirements.txt','requirements.txt')
(output/'validation.json').write_bytes((ROOT/'evidence/validation.json').read_bytes())
print(json.dumps({'note':str(VAULT/'Project'/f'{TITLE}.md'),'archive':str(archive),
 'productionFiles':len(summary['productionFiles']),'pythonTests':py['tests'],'jsScripts':len(js),'browserCombinations':32,
 'installedChanged':[]},indent=2))

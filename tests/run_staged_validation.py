import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
modules=['test_bandwidth_probe','test_codec_limits','test_speedtest','test_connection_methods','test_mode_defaults','test_staged_session','test_mode_files','test_host_app']
with (ROOT/'evidence'/'python-checks.log').open('w',encoding='utf-8') as log:
    result=unittest.TextTestRunner(stream=log,verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(modules))
summary={'observedUTC':datetime.now(timezone.utc).isoformat(),'modules':modules,'tests':result.testsRun,
    'failures':len(result.failures),'errors':len(result.errors),'skipped':len(result.skipped),
    'success':result.wasSuccessful()}
(ROOT/'evidence'/'python-checks.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
print(json.dumps(summary,indent=2))
if not result.wasSuccessful():
    print((ROOT/'evidence'/'python-checks.log').read_text(encoding='utf-8'))
    sys.exit(1)

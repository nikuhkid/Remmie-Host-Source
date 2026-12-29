"""Connection method IDs and bounded, credential-free attempt reporting."""
import re
import time
from collections import deque

METHODS = {'direct', 'https-poll', 'https-long-poll', 'https-sse', 'websocket', 'turn-tls', 'turn-tcp'}
LABELS = {'direct':'Existing connection', 'https-poll':'HTTPS polling', 'https-long-poll':'HTTPS long polling',
          'https-sse':'HTTPS event stream', 'websocket':'WebSocket', 'turn-tls':'TURN/TLS', 'turn-tcp':'TURN/TCP'}
STAGES = {'starting', 'setup', 'authenticated', 'connected', 'failed', 'cancelled', 'unavailable'}
TOKEN = re.compile(r'^[A-Za-z0-9_-]{16,128}$')


class Attempts:
    def __init__(self):
        self.rows = deque(maxlen=64)

    def record(self, attempt, method, stage, *, source='host', code=None):
        if (not isinstance(attempt, str) or not TOKEN.fullmatch(attempt)
                or method not in METHODS or stage not in STAGES or source not in ('host', 'client')):
            return False
        # Never store exception text, URLs, passwords, SDP or relay credentials.
        row = dict(id=attempt, method=method, stage=stage, source=source, updated=time.time())
        if type(code) is int and 100 <= code <= 599: row['httpStatus'] = code
        for previous in list(self.rows):
            if previous['id'] == attempt and previous['source'] == source:
                self.rows.remove(previous)
        self.rows.append(row)
        return True

    def report(self):
        return [dict(row) for row in self.rows]

    def import_client(self, rows):
        if not isinstance(rows, list): return
        for row in rows[-32:]:
            if isinstance(row, dict):
                self.record(row.get('id'), row.get('method'), row.get('stage'),
                            source='client', code=row.get('httpStatus'))


def turn_servers(servers, kind):
    if not isinstance(servers, list): return []
    prefix = 'turns:' if kind == 'tls' else 'turn:'
    result = []
    for server in servers[:8]:
        if not isinstance(server, dict): continue
        urls = server.get('urls', [])
        if isinstance(urls, str): urls = [urls]
        urls = [u for u in urls if isinstance(u, str) and u.startswith(prefix) and u.endswith('?transport=tcp')]
        if urls and all(isinstance(server.get(k), str) and server[k] for k in ('username', 'credential')):
            result.append(dict(urls=urls, username=server['username'], credential=server['credential']))
    return result


def format_attempts(rows):
    """One line per method, preserving host observation versus client report."""
    latest = {}
    for row in rows[-64:]:
        if isinstance(row, dict) and row.get('method') in METHODS:
            latest[row['method']] = row.get('id')
    lines = []
    for method, attempt in latest.items():
        values = {r.get('source'):r.get('stage') for r in rows[-64:]
                  if isinstance(r,dict) and r.get('method') == method and r.get('id') == attempt}
        observed = values.get('host', 'not observed')
        reported = values.get('client')
        lines.append(LABELS[method] + ': host ' + observed + (' · client ' + reported if reported else ''))
    return '\n'.join(lines)

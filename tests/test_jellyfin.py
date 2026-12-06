#!/usr/bin/env python3
"""Jellyfin: connecting with Quick Connect, asking for a library scan after filing, and edition file names.
Runs against a small fake Jellyfin server. Run: python3 tests/test_jellyfin.py"""
import json, os, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

tmp = tempfile.mkdtemp(prefix='rs-jf-')
os.makedirs(os.path.join(tmp, 'movies'))
calls = []
STATE = {'approved': False, 'admin': True, 'refresh_code': 204}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body=None):
        raw = json.dumps(body).encode() if body is not None else b''
        self.send_response(code)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        calls.append(('GET', self.path, self.headers.get('Authorization', '')))
        if self.path.startswith('/QuickConnect/Connect'):
            return self.reply(200, {'Authenticated': STATE['approved']})
        self.reply(404, {})

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(n) if n else b''
        calls.append(('POST', self.path, self.headers.get('Authorization', '')))
        if self.path == '/QuickConnect/Initiate':
            return self.reply(200, {'Code': '123456', 'Secret': 'S3CRET'})
        if self.path == '/Users/AuthenticateWithQuickConnect':
            assert json.loads(body)['Secret'] == 'S3CRET'
            return self.reply(200, {'AccessToken': 'TOKEN1', 'User': {'Name': 'alex', 'Policy': {'IsAdministrator': STATE['admin']}}})
        if self.path == '/Library/Refresh':
            return self.reply(STATE['refresh_code'])
        if self.path == '/Sessions/Logout':
            return self.reply(204)
        self.reply(404, {})


srv = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(RS_DATA=tmp, RS_MOVIES=os.path.join(tmp, 'movies'), RS_TV=tmp, RS_HOME=tmp,
                  RS_JELLYFIN_URL='http://127.0.0.1:%d' % srv.server_address[1])
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

events = []
rs.add_event = lambda lvl, msg, src='rip': events.append((lvl, msg))
rs.time.sleep = lambda s, _real=time.sleep: _real(0.01)     # Quick Connect polling without the 3 s waits
bad = 0


def check(label, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', label, got, '' if ok else ', want %r' % (want,)))


def wait_for(fn, secs=5):
    t0 = time.time()
    while time.time() - t0 < secs:
        if fn():
            return True
        time.sleep(0.02)
    return False


check('not connected: no scan asked', rs.jf_refresh(), False)
check('not connected: no calls', calls, [])

rs.jf_link_start()
check('code shown on the page', rs.jf_public()['code'], '123456')
STATE['approved'] = True
check('connects once approved', wait_for(lambda: rs.jf_public()['linked']), True)
check('remembers the user', (rs.jf_public()['user'], rs.jf_public()['admin']), ('alex', True))
check('code gone after connecting', rs.jf_public()['code'], None)
check('token kept on the NAS only', rs.jf_conf().get('token'), 'TOKEN1')

calls.clear()
check('scan asked', rs.jf_refresh(), True)
check('scan call carries the token', [(m, p, 'Token="TOKEN1"' in a) for m, p, a in calls], [('POST', '/Library/Refresh', True)])

STATE['refresh_code'] = 401
check('expired login reported', rs.jf_refresh(), False)
check('shown in settings', 'expired' in rs.jf_public()['error'], True)
STATE['refresh_code'] = 204
rs.jf_refresh()
check('error cleared once it works again', rs.jf_public()['error'], '')

calls.clear()
rs.after_filed()
check('a filed disc asks for a scan', wait_for(lambda: any(p == '/Library/Refresh' for _, p, _ in calls)), True)

rs.jf_unlink()
check('disconnected', rs.jf_public()['linked'], False)

# a non-admin approval is accepted but flagged
STATE.update(approved=True, admin=False)
rs.jf_link_start()
wait_for(lambda: rs.jf_public()['linked'])
check('non-admin flagged', (rs.jf_public()['linked'], rs.jf_public()['admin']), (True, False))
check('non-admin warning', any('administrator' in m for _, m in events), True)
rs.jf_unlink()

# editions are named the Jellyfin way
stage = os.path.join(tmp, 'stage'); os.makedirs(stage)
with open(os.path.join(stage, 'main.mkv'), 'wb') as f:
    f.write(b'x' * 4096)
meta = {'label': 'Gladiator (Extended)', 'kind': 'Movie', 'year': 2000, 'files': [{'name': 'main.mkv', 'dur': 10260}]}
job = {'doneBytes': 0, 'baseBytes': 0, 'totalBytes': 4096, 'done': [], 'pct': 0, 'mbps': 0, 'eta': -1, 'current': None, 'destDir': ''}
rs.own_like = lambda *a, **k: None
msg = rs.sort_disc(stage, meta, job)
check('edition file name', sorted(os.listdir(os.path.join(tmp, 'movies', 'Gladiator (2000)'))), ['Gladiator (2000) - Extended Edition.mkv'])
check('added message', msg, 'Added movie: Gladiator (2000)')

srv.shutdown()
print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

#!/usr/bin/env python3
"""Pokémon seasons in Jellyfin get the poster of their VIZ DVD set (the same cover as in Library > TV Shows), once each.
Other shows are left alone. Run: python3 tests/test_jellyfin_covers.py"""
import base64, json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

tmp = tempfile.mkdtemp(prefix='rs-jfcov-')
data = os.path.join(tmp, 'data')
os.makedirs(os.path.join(data, 'posters'))
S2, S9, S30, AV = 'a' * 32, 'b' * 32, 'c' * 32, 'd' * 32
posted = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(body))); self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith('/Items?'):
            return self.reply({'Items': [{'Id': 'P1', 'Name': 'Pokémon', 'Path': '/media/tv/Pokemon'},
                                         {'Id': 'A1', 'Name': 'Avatar: The Last Airbender', 'Path': '/media/tv/Avatar The Last Airbender (2005)'}]})
        if self.path.startswith('/Shows/P1/Seasons'):
            return self.reply({'Items': [{'Id': S2, 'IndexNumber': 2}, {'Id': S9, 'IndexNumber': 9}, {'Id': S30, 'IndexNumber': 30}]})
        if self.path.startswith('/Shows/A1/Seasons'):
            return self.reply({'Items': [{'Id': AV, 'IndexNumber': 1}]})
        self.send_response(404); self.send_header('Content-Length', '0'); self.end_headers()

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        posted.append((self.path, self.headers.get('Content-Type'), self.rfile.read(n), self.headers.get('Authorization') or ''))
        self.send_response(204); self.end_headers()


srv = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(RS_DATA=data, RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp, RS_JELLYFIN_URL='http://127.0.0.1:%d' % srv.server_address[1])
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


rs.jf_save({'token': 'T', 'uid': 'U1'})
cover = b'\xff\xd8\xff' + b'c' * 3000
for n in (2, 9):
    with open(os.path.join(data, 'posters', 'pokemon-season-%02d.img' % n), 'wb') as f:
        f.write(cover)
with open(os.path.join(data, 'posters', 'jf-%s.jpg' % S9), 'wb') as f:      # the Library's copy of Jellyfin's old poster
    f.write(b'old')

check('two seasons get their cover', rs.jf_cover_seasons(), 2)
check('posted to seasons 2 and 9 only', sorted(p[0] for p in posted), ['/Items/%s/Images/Primary' % S2, '/Items/%s/Images/Primary' % S9])
check('the picture is sent base64-encoded as a JPEG', (posted[0][1], base64.b64decode(posted[0][2]) == cover), ('image/jpeg', True))
check('with the Jellyfin login', 'Token="T"' in posted[0][3], True)
check('the Library forgets the old poster', os.path.exists(os.path.join(data, 'posters', 'jf-%s.jpg' % S9)), False)
check('remembered', json.load(open(os.path.join(data, 'jellyfin-covers.json'))), {S2: 2, S9: 9})
posted.clear()
check('once only: a poster changed later in Jellyfin stays', (rs.jf_cover_seasons(), posted), (0, []))
rs.jf_save({'token': '', 'uid': 'U1'})
check('not connected: nothing', rs.jf_cover_seasons(), 0)

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

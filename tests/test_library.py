#!/usr/bin/env python3
"""The Ripping Library: every movie from Jellyfin (newest first, posters fetched once and kept), or the Movies
folders when Jellyfin isn't connected. Run: python3 tests/test_library.py"""
import json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

tmp = tempfile.mkdtemp(prefix='rs-lib-')
movies = os.path.join(tmp, 'movies')
for n in ('Gladiator (2000)', 'F1 (2025)', '.ripstation', 'No Year Here'):
    os.makedirs(os.path.join(movies, n))
calls = []
ID1, ID2 = 'a' * 32, 'b' * 32


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        calls.append(self.path)
        if self.path == '/Users/Me':
            body, ctype = json.dumps({'Id': 'U1'}).encode(), 'application/json'
        elif self.path.startswith('/Items?'):
            body, ctype = json.dumps({'Items': [
                {'Id': ID1, 'Name': 'Project Hail Mary', 'ProductionYear': 2026, 'ImageTags': {'Primary': 'x'}},
                {'Id': ID2, 'Name': 'Michael', 'ProductionYear': 2026, 'ImageTags': {}}]}).encode(), 'application/json'
        elif self.path.startswith('/Items/%s/Images/Primary' % ID1):
            body, ctype = b'\xff\xd8' + b'j' * 500, 'image/jpeg'
        else:
            self.send_response(404); self.send_header('Content-Length', '0'); self.end_headers(); return
        self.send_response(200); self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(body))); self.end_headers()
        self.wfile.write(body)


srv = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(RS_DATA=tmp, RS_MOVIES=movies, RS_TV=tmp, RS_HOME=tmp, RS_JELLYFIN_URL='http://127.0.0.1:%d' % srv.server_address[1])
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

rs.add_event = lambda *a, **k: None
bad = 0


def check(label, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', label, got, '' if ok else ', want %r' % (want,)))


lib = rs.library(force=True)
check('not connected: from the folders', lib['source'], 'folders')
check('folders listed, work folder skipped', sorted((x['name'], x['year']) for x in lib['items']), [('F1', 2025), ('Gladiator', 2000), ('No Year Here', None)])
check('no Jellyfin calls yet', calls, [])

rs.jf_save({'token': 'T', 'device': 'd'})
lib = rs.library(force=True)
check('connected: from Jellyfin', lib['source'], 'jellyfin')
check('names, years, posters', [(x['name'], x['year'], x['poster']) for x in lib['items']],
      [('Project Hail Mary', 2026, '/libposter/%s.jpg' % ID1), ('Michael', 2026, None)])
check('asked newest first for the linked user', any('userId=U1' in c and 'SortBy=DateCreated' in c for c in calls), True)
n = len(calls); rs.library()
check('answer kept for a while', len(calls), n)

p = rs.lib_poster_file(ID1)
check('poster saved in the posters folder', p, os.path.join(rs.POSTERS, 'jf-%s.jpg' % ID1))
n = len(calls); rs.lib_poster_file(ID1)
check('poster fetched only once', len(calls), n)
check('odd ids refused', rs.lib_poster_file('../../settings'), None)
check('missing poster', rs.lib_poster_file('c' * 32), None)

srv.shutdown()
print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

#!/usr/bin/env python3
"""Season names in Jellyfin: 'Season 11 - Diamond & Pearl: Battle Dimension' for Pokémon, Avatar and Korra, locked so a
refresh keeps them; seasons named by hand and other shows are left alone. Runs against a small fake Jellyfin server.
Run: python3 tests/test_season_names.py"""
import json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

tmp = tempfile.mkdtemp(prefix='rs-sn-')
posts = []
SERIES = [{'Id': 'pk', 'Name': 'Pokémon', 'Path': '/data/tv/Pokemon'},
          {'Id': 'av', 'Name': 'Avatar: The Last Airbender', 'Path': '/data/tv/Avatar The Last Airbender (2005)'},
          {'Id': 'hz', 'Name': 'Pokémon Horizons', 'Path': '/data/tv/Pokemon Horizons'},
          {'Id': 'bb', 'Name': 'Bluey', 'Path': '/data/tv/Bluey'}]
SEASONS = {'pk': [{'Id': 'pk2', 'Name': 'Season 2', 'IndexNumber': 2, 'LockedFields': []},
                  {'Id': 'pk11', 'Name': 'Season 11', 'IndexNumber': 11, 'LockedFields': []},
                  {'Id': 'pk12', 'Name': 'My DP 3', 'IndexNumber': 12, 'LockedFields': ['Name']},
                  {'Id': 'pk99', 'Name': 'Season 99', 'IndexNumber': 99, 'LockedFields': []},
                  {'Id': 'pk0', 'Name': 'Specials', 'IndexNumber': 0, 'LockedFields': []}],
           'av': [{'Id': 'av1', 'Name': 'Season 1', 'IndexNumber': 1, 'LockedFields': ['Overview']}],
           'hz': [{'Id': 'hz1', 'Name': 'Season 1', 'IndexNumber': 1, 'LockedFields': []}],
           'bb': [{'Id': 'bb1', 'Name': 'Season 1', 'IndexNumber': 1, 'LockedFields': []}]}
ITEMS = {s['Id']: s for ss in SEASONS.values() for s in ss}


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
        p = self.path.split('?')[0]
        if p == '/Users/Me':
            return self.reply(200, {'Id': 'U1'})
        if p == '/Items':
            return self.reply(200, {'Items': SERIES})
        if p.startswith('/Shows/') and p.endswith('/Seasons'):
            return self.reply(200, {'Items': [{k: v for k, v in s.items() if k != 'LockedFields'} for s in SEASONS[p.split('/')[2]]]})
        if p.startswith('/Items/') and 'userId=U1' in self.path:
            return self.reply(200, dict(ITEMS[p.split('/')[2]], Overview='keep me'))
        self.reply(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        p = self.path.split('?')[0]
        if p.startswith('/Items/'):
            sid = p.split('/')[2]
            posts.append((sid, body.get('Name'), body.get('LockedFields'), body.get('Overview')))
            ITEMS[sid].update(Name=body['Name'], LockedFields=body['LockedFields'])
            return self.reply(204)
        self.reply(404, {})


srv = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(RS_DATA=tmp, RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp, RS_JELLYFIN_URL='http://127.0.0.1:%d' % srv.server_address[1])
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

rs.add_event = lambda *a, **k: None
bad = 0


def check(label, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', label, got, '' if ok else ', want %r' % (want,)))


check('Pokémon, spelled out', rs.season_title('Pokémon', 11), 'Season 11 - Diamond & Pearl: Battle Dimension')
check('folder name without accent', rs.season_title('Pokemon', 15), 'Season 15 - Black & White: Rival Destinies')
check('Avatar with the year on the folder', rs.season_title('Avatar The Last Airbender (2005)', 3), 'Season 3 - Book Three: Fire')
check('Korra', rs.season_title('The Legend of Korra', 2), 'Season 2 - Book Two: Spirits')
check('Horizons is its own show', rs.season_title('Pokémon Horizons', 1), None)
check('unknown season', rs.season_title('Pokémon', 99), None)
check('no abbreviations anywhere', [t for ts in rs.SEASON_TITLES.values() for t in ts.values()
                                    if any(w in t.split() for w in ('DP', 'BW', 'SM'))], [])

check('not connected: nothing done', rs.jf_name_seasons(), 0)
rs.jf_save({'token': 'T'})
check('renamed', rs.jf_name_seasons(), 3)
check('names, lock added, other fields kept', sorted(posts), [
    ('av1', 'Season 1 - Book One: Water', ['Overview', 'Name'], 'keep me'),
    ('pk11', 'Season 11 - Diamond & Pearl: Battle Dimension', ['Name'], 'keep me'),
    ('pk2', 'Season 2 - Adventures in the Orange Islands', ['Name'], 'keep me')])
check('named by hand: left alone', ITEMS['pk12']['Name'], 'My DP 3')
check('other shows left alone', (ITEMS['hz1']['Name'], ITEMS['bb1']['Name']), ('Season 1', 'Season 1'))
for sid in ('pk2', 'pk11', 'av1'):
    next(s for ss in SEASONS.values() for s in ss if s['Id'] == sid)['Name'] = ITEMS[sid]['Name']
posts.clear()
check('second run changes nothing', (rs.jf_name_seasons(), posts), (0, []))

srv.shutdown()
print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

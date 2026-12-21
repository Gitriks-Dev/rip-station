#!/usr/bin/env python3
"""Pokémon era collections in Jellyfin get matching, locked names that sort in era order ('Pokémon: Original Series
Collection', 'Pokémon: Diamond & Pearl Collection', ...), and each Pokémon movie sits in exactly one: the one its TMDB data
names. Jirachi and Deoxys, merged into the first collection by hand, go back to Advanced Generation (which is made again if
it was deleted). Other collections are left alone. Runs against a small fake Jellyfin server.
Run: python3 tests/test_pokemon_collections.py"""
import json, os, sys, tempfile, threading, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

tmp = tempfile.mkdtemp(prefix='rs-pc-')
BOXES = {'og': {'Id': 'og', 'Name': 'Pokémon Collection', 'ProviderIds': {'Tmdb': '34055'}, 'LockedFields': []},
         'dp': {'Id': 'dp', 'Name': 'Pokémon: Diamond and Pearl Collection', 'ProviderIds': {'Tmdb': '661026'}, 'LockedFields': []},
         'bw': {'Id': 'bw', 'Name': 'Pokémon: Black and White Collection', 'ProviderIds': {'Tmdb': '661028'}, 'LockedFields': ['Overview']},
         'hp': {'Id': 'hp', 'Name': 'Harry Potter Collection', 'ProviderIds': {'Tmdb': '1241'}, 'LockedFields': []}}
KIDS = {'og': ['m1', 'jir', 'deo', 'd2'], 'dp': ['d1', 'd2'], 'bw': ['b1'], 'hp': ['h1']}
COLL = {'m1': '34055', 'jir': '34055', 'deo': '34055', 'd1': '661026', 'd2': '661026', 'b1': '661028', 'h1': '1241'}
TMDB = {'jir': '36218', 'deo': '34065'}
MOVIES = {i: {'Id': i, 'Name': 'Movie ' + i, 'Overview': 'keep me', 'Trickplay': {'x': {}}, 'LockData': i in ('jir', 'deo'),
              'ProviderIds': {'Tmdb': TMDB.get(i, '9' + i), 'TmdbCollection': c}} for i, c in COLL.items()}
made = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body=None):
        raw = json.dumps(body).encode() if body is not None else b''
        self.send_response(code)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def q(self):
        return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()}

    def do_GET(self):
        p, q = self.path.split('?')[0], self.q()
        if p == '/Users/Me':
            return self.reply(200, {'Id': 'U1'})
        if p == '/Items' and q.get('IncludeItemTypes') == 'BoxSet':
            return self.reply(200, {'Items': [{k: v for k, v in b.items() if k != 'LockedFields'} for b in BOXES.values()]})
        if p == '/Items' and q.get('ParentId'):
            return self.reply(200, {'Items': [dict(MOVIES[i]) for i in KIDS.get(q['ParentId'], [])]})
        if p.startswith('/Items/'):
            i = p.split('/')[2]
            return self.reply(200, json.loads(json.dumps(BOXES.get(i) or MOVIES[i])))
        self.reply(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        p, q = self.path.split('?')[0], self.q()
        if p == '/Collections':
            bid = 'new%d' % len(made)
            made.append(q['Name'])
            BOXES[bid] = {'Id': bid, 'Name': q['Name'], 'ProviderIds': {}, 'LockedFields': []}
            KIDS[bid] = q['Ids'].split(',')
            return self.reply(200, {'Id': bid})
        if p.startswith('/Collections/'):
            KIDS[p.split('/')[2]] += [i for i in q['Ids'].split(',') if i not in KIDS[p.split('/')[2]]]
            return self.reply(204)
        if p.startswith('/Items/'):
            i = p.split('/')[2]
            if 'Trickplay' in body:                      # real Jellyfin: error 500 reading its own trickplay info back
                return self.reply(500, {})
            if any(f not in ('Name', 'Overview', 'Genres', 'Tags') for f in body.get('LockedFields') or []):
                return self.reply(400, {})               # real Jellyfin: not a field that can be locked
            (BOXES if i in BOXES else MOVIES)[i] = body
            return self.reply(204)
        self.reply(404, {})

    def do_DELETE(self):
        p, q = self.path.split('?')[0], self.q()
        if p.startswith('/Collections/'):
            KIDS[p.split('/')[2]] = [i for i in KIDS[p.split('/')[2]] if i not in q['Ids'].split(',')]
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


era = lambda name, tmdb='': (rs.pokemon_era({'Name': name, 'ProviderIds': {'Tmdb': tmdb}}) or (0, None))[1]
check('first collection', era('Pokémon Collection', '34055'), 'Pokémon: Original Series Collection')
check('by words', era('Pokémon: Diamond and Pearl Collection'), 'Pokémon: Diamond & Pearl Collection')
check('alternate continuity', era('Pokémon: Alternate Continuity Collection'), 'Pokémon: Alternate Continuity Collection')
check('Sun and Moon', era('Pokemon Sun and Moon Collection'), 'Pokémon: Sun & Moon Collection')
check('not Pokémon', era('Harry Potter Collection'), None)

check('not connected: nothing done', rs.jf_pokemon_collections(), 0)
rs.jf_save({'token': 'T'})
rs.jf_pokemon_collections()
check('names', sorted(b['Name'] for b in BOXES.values()), sorted([
    'Pokémon: Original Series Collection', 'Pokémon: Diamond & Pearl Collection', 'Pokémon: Black & White Collection',
    'Harry Potter Collection', 'Pokémon: Advanced Generation Collection']))
check('names locked, other locks kept', (BOXES['og']['LockedFields'], BOXES['bw']['LockedFields']),
      (['Name'], ['Overview', 'Name']))
check('era order', [BOXES[b]['ForcedSortName'] for b in ('og', 'dp', 'bw')],
      ['Pokemon 01 Pokémon: Original Series Collection', 'Pokemon 03 Pokémon: Diamond & Pearl Collection',
       'Pokemon 04 Pokémon: Black & White Collection'])
check('Advanced Generation made again for Jirachi and Deoxys', (made, sorted(KIDS['new0'])),
      (['Pokémon: Advanced Generation Collection'], ['deo', 'jir']))
check('it carries its TMDB number', BOXES['new0']['ProviderIds'], {'Tmdb': '661025'})
check('their TMDB data put back and unlocked', [(MOVIES[i]['ProviderIds']['TmdbCollection'], MOVIES[i]['LockData'], MOVIES[i]['Overview'])
                                                 for i in ('jir', 'deo')], [('661025', False, 'keep me')] * 2)
check('each movie in exactly one', {k: sorted(v) for k, v in KIDS.items()},
      {'og': ['m1'], 'dp': ['d1', 'd2'], 'bw': ['b1'], 'hp': ['h1'], 'new0': ['deo', 'jir']})
check('second run changes nothing', (rs.jf_pokemon_collections(), len(made)), (0, 1))

srv.shutdown()
print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

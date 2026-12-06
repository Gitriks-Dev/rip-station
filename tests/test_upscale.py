#!/usr/bin/env python3
"""Pokémon Queue: Pokémon DVD episodes are filed as '- 480p DVD' and queued; the PC is let in once, gets an episode,
reports progress, hands back the upscale, which is filed as '- 1080p Upscale' and grouped with the DVD episode in
Jellyfin. Runs against a small fake Jellyfin server. Run: python3 tests/test_upscale.py"""
import json, os, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

tmp = tempfile.mkdtemp(prefix='rs-up-')
tv = os.path.join(tmp, 'tv')
os.makedirs(tv)
merged = []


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
        if self.path.startswith('/Users/Me'):
            return self.reply(200, {'Id': 'u1'})
        if self.path.startswith('/Items?'):
            return self.reply(200, {'Items': [{'Id': 's1', 'Path': '/data/tv/Pokemon'}, {'Id': 's2', 'Path': '/data/tv/Avatar'}]})
        if self.path.startswith('/Shows/s1/Episodes'):
            assert 'season=1' in self.path, self.path
            if merged:
                return self.reply(200, {'Items': [{'Id': 'e1', 'Path': '/data/tv/Pokemon/Season 01/Pokemon - S01E01 - 1080p Upscale.mkv',
                                                   'MediaSources': [{'Path': '/data/tv/Pokemon/Season 01/Pokemon - S01E01 - 1080p Upscale.mkv'},
                                                                    {'Path': '/data/tv/Pokemon/Season 01/Pokemon - S01E01 - 480p DVD.mkv'}]}]})
            return self.reply(200, {'Items': [
                {'Id': 'e1', 'Path': '/data/tv/Pokemon/Season 01/Pokemon - S01E01 - 480p DVD.mkv', 'MediaSources': []},
                {'Id': 'e2', 'Path': '/data/tv/Pokemon/Season 01/Pokemon - S01E01 - 1080p Upscale.mkv', 'MediaSources': []},
                {'Id': 'e3', 'Path': '/data/tv/Pokemon/Season 01/Pokemon - S01E02 - 480p DVD.mkv', 'MediaSources': []}]})
        self.reply(404, {})

    def do_POST(self):
        if self.path.startswith('/Videos/MergeVersions'):
            merged.append(self.path)
            return self.reply(204)
        if self.path == '/Library/Refresh':
            return self.reply(204)
        self.reply(404, {})


srv = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=tmp, RS_TV=tv, RS_HOME=tmp, RS_UP_LINK_WAIT='0.05',
                  RS_JELLYFIN_URL='http://127.0.0.1:%d' % srv.server_address[1])
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

events = []
rs.add_event = lambda lvl, msg, src='rip': events.append((lvl, msg))
rs.notify = lambda *a, **k: None
rs.own_like = lambda *a, **k: None
rs.jf_save({'token': 'TOK', 'uid': 'u1', 'admin': True})
bad = 0


def check(label, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s: %r%s' % ('ok  ' if ok else 'FAIL', label, got, '' if ok else ', want %r' % (want,)))


check('Pokémon is Pokémon', [rs.is_pokemon(x) for x in ('POKEMON_S1_D1', 'Pokémon (1997)', 'Pokemon Indigo League', 'Avatar')], [True, True, True, False])


def file_disc(label, sd, n=2):
    stage = os.path.join(tv, '.ripstation', label)
    os.makedirs(stage, exist_ok=True)
    files = []
    for i in range(n):
        name = '%s_t%02d.mkv' % (label, i)
        open(os.path.join(stage, name), 'w').write('episode %d' % i)
        files.append({'name': name, 'dur': 1320, 'id': i})
    return rs.sort_disc(stage, {'label': label, 'kind': 'TV show', 'files': files, 'sd': sd},
                        {'baseBytes': 0, 'totalBytes': 1, 'doneBytes': 0, 'done': []})


# 1. A Pokémon DVD: episodes get '- 480p DVD' and go in the queue
file_disc('Pokemon Season 1 Disc 1', True)
check('DVD episodes named by resolution', sorted(os.listdir(os.path.join(tv, 'Pokemon', 'Season 01'))),
      ['Pokemon - S01E01 - 480p DVD.mkv', 'Pokemon - S01E02 - 480p DVD.mkv'])
items = rs.up_data()['items']
check('queued', [(i['label'], i['status']) for i in items], [('Pokemon S01E01', 'waiting'), ('Pokemon S01E02', 'waiting')])
# disc 2 continues after the DVD episodes already there
file_disc('Pokemon Season 1 Disc 2', True, 1)
check('disc 2 continues numbering', os.path.exists(os.path.join(tv, 'Pokemon', 'Season 01', 'Pokemon - S01E03 - 480p DVD.mkv')), True)
# 2. Not Pokémon, or a Pokémon Blu-ray: named as before and not queued
file_disc('Avatar Book 1 Disc 1', True, 1)
file_disc('Pokemon Horizons Season 1 Disc 1', False, 1)
check('other shows untouched', sorted(os.listdir(os.path.join(tv, 'Avatar', 'Season 01'))), ['Avatar - S01E01.mkv'])
check('HD Pokémon untouched', sorted(os.listdir(os.path.join(tv, 'Pokemon Horizons', 'Season 01'))), ['Pokemon Horizons - S01E01.mkv'])
check('queue size', len(rs.up_data()['items']), 3)

# 3. The PC: not let in yet
code, r = rs.up_worker('/api/upscale/next', '', {})
check('unknown PC refused', code, 401)
code, r = rs.up_worker('/api/upscale/hello', '', {'name': 'GAMING-PC'})
pair = r.get('pending')
check('asks to be let in', bool(pair) and rs.up_public()['pair'][0]['name'], 'GAMING-PC')
code, r = rs.up_worker('/api/upscale/hello', '', {'name': 'GAMING-PC', 'code': pair})
check('still waiting', r, {'pending': pair})
rs.handle_cmd('up-allow', pair)
code, r = rs.up_worker('/api/upscale/hello', '', {'name': 'GAMING-PC', 'code': pair})
tok = r.get('token')
check('gets its key', bool(tok), True)
code, r = rs.up_worker('/api/upscale/hello', tok, {'name': 'GAMING-PC'})
check('key works', r.get('ok'), True)

# 4. Work: next, progress, pause stops it, resume, next again
code, r = rs.up_worker('/api/upscale/next', tok, {})
it = r['item']
check('first episode handed out', it['label'], 'Pokemon S01E01')
check('progress accepted', rs.up_worker('/api/upscale/progress', tok, {'id': it['id'], 'pct': 12.5, 'step': 'Upscaling', 'fps': 41})[1], {'go': True})
check('state shows it', rs.up_public()['current']['pct'], 12.5)
rs.up_worker('/api/upscale/progress', tok, {'id': it['id'], 'pct': 13, 'pc': {'cpu': 31.5, 'gpu': 98, 'gpuTemp': 71, 'cpuTemp': 'hot', 'vram': -1}})
check('PC load and temps shown', rs.up_public()['current']['hw'], {'cpu': 31.5, 'gpu': 98.0, 'gpuTemp': 71.0})
rs.handle_cmd('up-pause', '')
check('pause stops the PC', rs.up_worker('/api/upscale/progress', tok, {'id': it['id'], 'pct': 13})[1], {'go': False})
check('nothing while paused', rs.up_worker('/api/upscale/next', tok, {})[1], {'item': None, 'paused': True, 'atOnce': 2})
rs.handle_cmd('up-resume', '')
code, r = rs.up_worker('/api/upscale/next', tok, {})
check('same episode starts over', r['item']['id'], it['id'])

# 5. Done: the upscale arrives and is filed next to the DVD episode, then grouped in Jellyfin
os.makedirs(rs.UP_DIR, exist_ok=True)
open(os.path.join(rs.UP_DIR, it['id'] + '.mkv'), 'w').write('upscaled')
check('done accepted', rs.up_worker('/api/upscale/done', tok, {'id': it['id']})[1], {'ok': True})
for _ in range(200):
    if rs.up_find(it['id'])['status'] == 'done':
        break
    time.sleep(0.05)
x = rs.up_find(it['id'])
check('filed and grouped', (x['status'], x['out']), ('done', 'Pokemon/Season 01/Pokemon - S01E01 - 1080p Upscale.mkv'))
check('both versions on the NAS', sorted(f for f in os.listdir(os.path.join(tv, 'Pokemon', 'Season 01')) if 'S01E01' in f),
      ['Pokemon - S01E01 - 1080p Upscale.mkv', 'Pokemon - S01E01 - 480p DVD.mkv'])
check('Jellyfin asked to group e1+e2', merged, ['/Videos/MergeVersions?ids=e1,e2'])
check('drop folder empty', os.listdir(rs.UP_DIR), [])

# 6. A failure retries once, then shows as failed; Retry puts it back
code, r = rs.up_worker('/api/upscale/next', tok, {})
it2 = r['item']
rs.up_worker('/api/upscale/fail', tok, {'id': it2['id'], 'error': 'out of memory'})
check('first failure goes back in line', rs.up_find(it2['id'])['status'], 'waiting')
code, r = rs.up_worker('/api/upscale/next', tok, {})
rs.up_worker('/api/upscale/fail', tok, {'id': r['item']['id'], 'error': 'out of memory'})
check('second failure stops', rs.up_find(it2['id'])['status'], 'failed')
rs.handle_cmd('up-retry', 'failed')
check('retry', rs.up_find(it2['id'])['status'], 'waiting')

# 7. A PC that goes quiet loses its episode
code, r = rs.up_worker('/api/upscale/next', tok, {})
rs.up_find(r['item']['id'])['heard'] = time.time() - rs.UP_LEASE - 5
rs.up_reap()
check('quiet PC: back in line', rs.up_find(r['item']['id'])['status'], 'waiting')

# 8. Missing file: refused, DVD episode untouched
code, r = rs.up_worker('/api/upscale/next', tok, {})
rs.up_worker('/api/upscale/done', tok, {'id': r['item']['id']})
for _ in range(100):
    if rs.up_find(r['item']['id'])['status'] == 'failed':
        break
    time.sleep(0.05)
check('missing upscale fails', rs.up_find(r['item']['id'])['status'], 'failed')

# 9. Saved to disk and read back; the page list; scan finds nothing new
rs.UP['data'] = None
check('kept across restarts', len(rs.up_data()['items']), 3)
check('page list', len(rs.up_list()['items']), 3)
rs.up_scan()
check('scan adds nothing', len(rs.up_data()['items']), 3)
rs.handle_cmd('up-remove', it2['id'])
rs.up_scan()
check('scan finds a removed one again', len(rs.up_data()['items']), 3)
sys.exit(1 if bad else 0)

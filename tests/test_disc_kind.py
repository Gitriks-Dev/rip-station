#!/usr/bin/env python3
"""'Wrong kind of disc?' on the page: you tell Rip Station a disc is one movie, several movies or a TV show's
season and disc; the disc is read again and ripped that way, and the choice is kept for that disc.
Run: python3 tests/test_disc_kind.py"""
import os, sys, json, tempfile

tmp = tempfile.mkdtemp(prefix='rs-kind-')
for d in ('data', 'movies', 'tv', 'home'):
    os.makedirs(os.path.join(tmp, d))
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=os.path.join(tmp, 'movies'), RS_TV=os.path.join(tmp, 'tv'),
                  RS_HOME=os.path.join(tmp, 'home'), RS_DRIVE=os.path.join(tmp, 'drive'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

rs.own_like = lambda *a, **k: None
rs.add_event = lambda *a, **k: None
bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


hd = [{1: 'Video', 19: '1920x1080'}]


def title(tid, mins, segs, chapters=12):
    return {'id': tid, 'dur': int(mins * 60), 'chapters': chapters, 'segs': segs.split(','), 'bytes': 1e9, 'streams': hd}


# two 96-min films, named like a TV season, but SD-looking info so the automatic check can't tell
two = {'name': 'SOME SHOW SEASON 2 DISC 1', 'titles': [dict(title(0, 96, '12'), streams=[]), dict(title(1, 96, '0'), streams=[])]}
check('one movie: the longest title', [x['id'] for x in rs.choose_titles(two, 'movie')['titles']], [0])
plan = rs.choose_titles(two, 'movies')
check('several movies: both, as films', (plan['type'], plan.get('movies'), [x['id'] for x in plan['titles']]), ('Movie', True, [0, 1]))
check('several movies but only one long title: one movie', [x['id'] for x in rs.choose_titles({'name': 'X', 'titles': [title(0, 100, '1'), title(1, 3, '2')]}, 'movies')['titles']], [0])
# a movie disc you say is a TV show: its four 22-min episodes
eps = {'name': 'Show Season 3 Disc 2', 'titles': [title(k, 22, str(k), 5) for k in range(4)] + [title(9, 88, '0,1,2,3', 20)]}
check('TV show: the episodes', [x['id'] for x in rs.choose_titles(eps, 'tv')['titles']], [0, 1, 2, 3])
check('TV show of one long video: ripped and cut into episodes', rs.choose_titles({'name': 'Show Season 1 Disc 1', 'titles': [title(0, 120, '1')]}, 'tv').get('split'), True)

# set-kind for the disc in the drive
rs.S['volume'] = 'POKEMON BLACK AND WHITE DISC 1'
rs.S['phase'] = 'disc'
check('no disc in the drive', (lambda v: (rs.S.update(volume=None), rs.set_disc_kind('{"kind":"movie"}'), rs.S.update(volume=v))[1])(rs.S['volume']), 'There is no disc in the drive.')
check('TV show needs a season', rs.set_disc_kind(json.dumps({'kind': 'tv', 'show': 'Pokemon'})), 'Enter the season and disc numbers.')
check('nonsense kind', rs.set_disc_kind(json.dumps({'kind': 'x'})), 'Pick what the disc is.')
rs.R.force = False
check('several movies saved', rs.set_disc_kind(json.dumps({'kind': 'movies'})), '')
check('remembered for this disc', rs.disc_kind('POKEMON BLACK AND WHITE DISC 1'), {'kind': 'movies'})
check('the disc is read again', rs.R.force, True)
stopped = []
rs.stop_now = lambda e: stopped.append(e) or True
rs.S['phase'] = 'ripping'
check('TV show saved', rs.set_disc_kind(json.dumps({'kind': 'tv', 'show': ' Pokemon ', 'season': '14', 'disc': '2'})), '')
check('a rip going is stopped first', stopped, [False])
check('TV show remembered', rs.disc_kind('POKEMON BLACK AND WHITE DISC 1'), {'kind': 'tv', 'show': 'Pokemon', 'season': 14, 'disc': 2})
check('shown on the page as', rs.kind_text(rs.disc_kind('POKEMON BLACK AND WHITE DISC 1')), 'Pokemon season 14, disc 2')
check('back to automatic', (rs.set_disc_kind('{"kind":"auto"}'), rs.disc_kind('POKEMON BLACK AND WHITE DISC 1'))[1], None)

# the whole rip goes your way: a season-looking disc you say holds several movies
rs.S['phase'] = 'disc'
rs.set_disc_kind(json.dumps({'kind': 'movies'}))
disc = {'name': 'SOME SHOW SEASON 2 DISC 1', 'titles': [dict(title(0, 96, '12'), streams=[], bytes=1000), dict(title(1, 96, '0'), streams=[], bytes=1000)]}
rs.S['volume'] = 'SOME SHOW SEASON 2 DISC 1'
rs.set_disc_kind(json.dumps({'kind': 'movies'}))
rs.parse_info = lambda lines: json.loads(json.dumps(disc))


def fake(args, on_progress=None, minlen=None):
    if args[0] == 'mkv':
        open(os.path.join(args[-1], '%s_t%02d.mkv' % (disc['name'], int(args[2]))), 'wb').write(b'x' * 1000)
        return ['MSG:5036,0,1,"Copy complete. 1 titles saved."'], 0, 1
    return [], 0, 1


rs.run_makemkv = fake
for n in ('set_read_speed', 'eject', 'notify', 'ensure_key', 'start_probe', 'note_long_rip'):
    setattr(rs, n, lambda *a, **k: None)
rs.get_poster = lambda *a, **k: None
rs.disc_name = lambda name, vol: name
rs.rip_disc('SOME SHOW SEASON 2 DISC 1|1')
d = rs.S['disc']
check('ripped as two movies', (d['kind'], [f['n'] for f in d.get('films') or []]), ('Movie', [1, 2]))
check('the page says you set it', d.get('told'), 'several movies')

print('\nall passed' if not bad else '\n%d failed' % bad)
sys.exit(1 if bad else 0)

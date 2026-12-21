#!/usr/bin/env python3
"""A disc of several movies: each movie you've picked is sent off to be filed as soon as it's ripped, not when the
whole disc is done. Unpicked ones stay with the disc. A movie filed early is skipped if the disc is ripped again.
Run: python3 tests/test_early_filing.py"""
import os, sys, json, tempfile

tmp = tempfile.mkdtemp(prefix='rs-early-')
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


def title(tid, mins):
    return {'id': tid, 'dur': int(mins * 60), 'chapters': 12, 'segs': [str(tid)], 'bytes': 1000, 'streams': []}


ripped = []


def fake(args, on_progress=None, minlen=None):
    if args[0] == 'mkv':
        ripped.append(int(args[2]))
        open(os.path.join(args[-1], '%s_t%02d.mkv' % (disc['name'], int(args[2]))), 'wb').write(b'x' * 1000)
        if on_progress:
            on_progress(1, 1, 1)
        return ['MSG:5036,0,1,"Copy complete. 1 titles saved."'], 0, 1
    return [], 0, 1


rs.run_makemkv = fake
for n in ('set_read_speed', 'eject', 'notify', 'ensure_key', 'start_probe', 'note_long_rip'):
    setattr(rs, n, lambda *a, **k: None)
rs.get_poster = lambda *a, **k: None
rs.disc_name = lambda name, vol: name


def drain():
    out = []
    while not rs.SORT_Q.empty():
        out.append(rs.SORT_Q.get())
    return out


def rip(name, picks):
    global disc
    disc = {'name': name, 'titles': [title(0, 96), title(1, 96)]}
    rs.parse_info = lambda lines: json.loads(json.dumps(disc))
    rs.S.update(volume=name, phase='disc')
    rs.set_disc_kind(json.dumps({'kind': 'movies'}))
    for n, nm in picks.items():
        rs.picks_remember(rs.film_key(name, n), {'name': nm, 'year': 2011, 'tmdb': ''})
    del ripped[:]
    rs.rip_disc(name + '|1')
    return drain()


base = os.path.join(tmp, 'movies', rs.STAGE_DIR)

# movie 1 picked, movie 2 not: movie 1 goes off on its own, movie 2 waits with the disc
q = rip('TWO FILMS DISC', {1: 'Film One'})
check('queued: movie 1 on its own, then the disc', [os.path.basename(x) for x in q], ['TWO FILMS DISC - movie 1', 'TWO FILMS DISC'])
j1 = rs.read_job(q[0])
check('movie 1 job', (j1['films'], [f['film'] for f in j1['files']], os.listdir(q[0]) and sorted(os.listdir(q[0]))),
      ({'1': {'name': 'Film One', 'year': 2011, 'tmdb': ''}}, [1], ['TWO FILMS DISC_t00.mkv', 'job.json']))
jd = rs.read_job(q[1])
check('the disc keeps only movie 2', ([f['film'] for f in jd['files']], jd['films']), ([2], {}))
check('movie 1 file left the disc folder', os.path.exists(os.path.join(q[1], 'TWO FILMS DISC_t00.mkv')), False)

# both picked: both go off early and the disc's own folder is gone
q = rip('BOTH PICKED', {1: 'Film A', 2: 'Film B'})
check('queued: each movie on its own', [os.path.basename(x) for x in q], ['BOTH PICKED - movie 1', 'BOTH PICKED - movie 2'])
check("the disc's own folder is removed", os.path.exists(os.path.join(base, 'BOTH PICKED')), False)

# ripped again (say the rip was cut off after movie 1 was filed): movie 1 isn't ripped a second time
q = rip('TWO FILMS DISC', {1: 'Film One'})
check('nothing ripped twice', ripped, [])
check('movie 1 filed earlier, movie 2 kept', [r['note'] for r in rs.S['disc']['titles']], ['filed earlier', 'already ripped earlier'])

# the early job files like any multi-movie disc
rs.find_folder = lambda *a, **k: None
rs.default_to_surround = lambda *a, **k: None
moved = []
rs.move_verified = lambda src, dst, share, job: moved.append(os.path.relpath(dst, os.path.join(tmp, 'movies')))
st = os.path.join(base, 'BOTH PICKED - movie 2')
meta = rs.read_job(st)
check('filed as its pick', rs.sort_disc(st, meta, {}), 'Added movies: Film B (2011)')
check('to its own folder', moved, [os.path.join('Film B (2011)', 'Film B (2011).mkv')])

print('\nall passed' if not bad else '\n%d failed' % bad)
sys.exit(1 if bad else 0)

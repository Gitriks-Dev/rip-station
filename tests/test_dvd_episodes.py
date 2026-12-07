#!/usr/bin/env python3
"""A DVD's title segments are cell numbers that start again in each title set, so different episodes can have the
same segments. 'Pokemon Orange Islands Disc 1' (11 episodes of 20:20 and a 3:45 Play All) was picked as 2 episodes.
Run: python3 tests/test_dvd_episodes.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-dvd-eps-')
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


def disc(ep_segs, pa_segs):
    t = [{'id': 0, 'dur': 61, 'chapters': 1, 'segs': ['1'], 'bytes': 1e7}]
    for n in range(11):
        t.append({'id': n + 1, 'dur': 1220 - (n % 3), 'chapters': 5, 'segs': ep_segs(n), 'bytes': 6e8})
    t.append({'id': 12, 'dur': 13519, 'chapters': 55, 'segs': pa_segs, 'bytes': 7e9})
    return {'name': 'Pokemon Orange Islands Disc 1', 'titles': t}


# segments as cell ranges, as MakeMKV reports them for this disc's title sets (4 or 3 cells per episode)
plan = rs.choose_titles(disc(lambda n: ['1-4'] if n % 3 == 0 else ['1-3'], ['1-4', '1-3', '1-3'] * 10))
check('ranges: all 11 episodes', [x['id'] for x in plan['titles']], list(range(1, 12)))
check('ranges: a TV show', plan['type'], 'TV show')
check('ranges: covers the Play All', round(plan['coverage'], 2), 0.99)

# segments as cell lists
plan = rs.choose_titles(disc(lambda n: ['1', '2', '3', '4'] if n % 3 == 0 else ['1', '2', '3'], [str(i) for i in range(1, 31)]))
check('cell lists: all 11 episodes', [x['id'] for x in plan['titles']], list(range(1, 12)))

# Blu-ray clip files still pair an episode with its intro + episode cut
bd = {'name': 'Some Show Season 1 Disc 1', 'titles': [
    {'id': 0, 'dur': 1300, 'chapters': 6, 'segs': ['00010'], 'bytes': 5e9},
    {'id': 1, 'dur': 1330, 'chapters': 7, 'segs': ['00009', '00010'], 'bytes': 5e9},
    {'id': 2, 'dur': 1310, 'chapters': 6, 'segs': ['00011'], 'bytes': 5e9},
    {'id': 3, 'dur': 1320, 'chapters': 6, 'segs': ['00012'], 'bytes': 5e9}]}
check('Blu-ray alternate cut still counted once', [x['id'] for x in rs.choose_titles(bd)['titles']], [1, 2, 3])
check('clip_segs', (rs.clip_segs({'segs': ['00800', '00801']}), rs.clip_segs({'segs': ['1-4']}), rs.clip_segs({'segs': []})),
      (True, False, False))

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

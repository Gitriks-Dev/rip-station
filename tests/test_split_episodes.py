#!/usr/bin/env python3
"""TV DVDs whose episodes are only chapters of one long title (Pokémon season sets) are ripped as one file and cut
into episodes at the chapter marks. Run: python3 tests/test_split_episodes.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-split-')
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


def chapters(*lens):
    starts, t = [], 0.0
    for x in lens:
        starts.append(t)
        t += x
    return starts, t


# Pokemon Season 9 Disc 1 (Dec 6, 2026): one title, 2:49:07, 33 cells. A short opening, then 8 episodes of 4 chapters.
ep = [300, 410, 330, 230]                      # 21 min 10 s
starts, total = chapters(*([25] + ep * 8))
g = rs.episode_groups(starts, total)
check('8 episodes', len(g or []), 8)
check('first episode keeps the opening', g[:3], [0, 5, 9])
check('cut every 4 chapters after that', g[3:], [13, 17, 21, 25, 29])

# Episodes of slightly different length still split evenly
eps = [[290, 420, 310, 250], [300, 400, 340, 240], [280, 430, 300, 260], [310, 390, 330, 250]] * 2
starts, total = chapters(*[c for e in eps for c in e])
check('uneven chapters, 8 episodes', rs.episode_groups(starts, total), [0, 4, 8, 12, 16, 20, 24, 28])

# One chapter per episode
starts, total = chapters(*[1290] * 6)
check('one chapter per episode', rs.episode_groups(starts, total), [0, 1, 2, 3, 4, 5])

# No even split: a 90-minute film with a few chapters is never cut
starts, total = chapters(600, 3000, 1800)
check('no even split', rs.episode_groups(starts, total), None)
check('no chapters', rs.episode_groups([], 5000), None)

# Picking: a season disc with one long title is a TV show to cut up; a film disc is left alone
long_t = {'id': 0, 'dur': 10147.0, 'chapters': 33, 'segs': [], 'bytes': 7.5 * 2**30, 'file': ''}
plan = rs.choose_titles({'name': 'Pokemon Season 9 Disc 1', 'titles': [long_t]})
check('season disc plan', (plan['type'], plan.get('split'), [t['id'] for t in plan['titles']]), ('TV show', True, [0]))
plan = rs.choose_titles({'name': 'Some Movie', 'titles': [dict(long_t, chapters=20)]})
check('film disc is a movie', (plan['type'], plan.get('split')), ('Movie', None))
plan = rs.choose_titles({'name': 'Pokemon Season 9 Disc 1', 'titles': [dict(long_t, chapters=1)]})
check('no chapters: nothing to cut', plan, None)

# Cutting: mkvmerge is asked to split before the first chapter of each episode after the first
stage = os.path.join(tmp, 'stage')
os.makedirs(stage)
src = 'Pokemon Season 9 Disc 1_t00.mkv'
open(os.path.join(stage, src), 'wb').write(b'x' * 800)
starts, total = chapters(*([25] + ep * 8))
rs.chapter_starts = lambda path, timeout=120: (starts, total)
rs.shutil.which = lambda name: '/usr/bin/' + name
seen = {}


def fake_mkvmerge(cmd, timeout, text=True):
    seen['cmd'] = cmd
    for n in range(1, 9):
        open(os.path.join(stage, 'Pokemon Season 9 Disc 1_ep-%03d.mkv' % n), 'wb').write(b'x' * 100)
    return 0, 'ok'


rs.run_proc = fake_mkvmerge
made = rs.split_episodes(stage, {'name': src, 'dur': total, 'id': 0}, 'Pokemon Season 9 Disc 1')
check('split points', seen['cmd'][seen['cmd'].index('--split') + 1], 'chapters:6,10,14,18,22,26,30')
check('episode files in order', [m['name'] for m in made][:2], ['Pokemon Season 9 Disc 1_ep-001.mkv', 'Pokemon Season 9 Disc 1_ep-002.mkv'])
check('episode lengths', [round(m['dur']) for m in made], [1295] + [1270] * 7)
check('long video removed', os.path.exists(os.path.join(stage, src)), False)

# A failed cut keeps the long video and removes half-made pieces
open(os.path.join(stage, src), 'wb').write(b'x' * 800)
for x in os.listdir(stage):
    if '_ep-' in x:
        os.remove(os.path.join(stage, x))
rs.run_proc = lambda cmd, timeout, text=True: (2, 'Error: no space')
try:
    rs.split_episodes(stage, {'name': src, 'dur': total, 'id': 0}, 'Pokemon Season 9 Disc 1')
    check('failed cut raises', False, True)
except RuntimeError as e:
    check('failed cut raises', 'exit 2' in str(e), True)
check('long video kept', os.path.exists(os.path.join(stage, src)), True)
check('no pieces left', [x for x in os.listdir(stage) if '_ep-' in x], [])

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

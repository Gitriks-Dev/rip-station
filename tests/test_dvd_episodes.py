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

# 'Pokemon Orange Islands Disc 2': three videos of 4, 3 and 4 episodes - rip all three and cut each one up
d2 = {'name': 'Pokemon Orange Islands Disc 2', 'titles': [
    {'id': 0, 'dur': 5233, 'chapters': 20, 'segs': ['1-13'], 'bytes': 2.4e9},
    {'id': 1, 'dur': 3931, 'chapters': 15, 'segs': ['1-10'], 'bytes': 1.8e9},
    {'id': 2, 'dur': 5244, 'chapters': 20, 'segs': ['1-13'], 'bytes': 2.4e9}]}
plan = rs.choose_titles(d2)
check('disc 2: all three videos, to be cut', ([x['id'] for x in plan['titles']], plan.get('split')), ([0, 1, 2], True))
check('disc 2 with a Play All: left out', [x['id'] for x in rs.choose_titles(
    {'name': d2['name'], 'titles': d2['titles'] + [{'id': 3, 'dur': 14408, 'chapters': 55, 'segs': ['1-36'], 'bytes': 6.6e9}]})['titles']], [0, 1, 2])
# not blocks: a drama disc of 44-minute episodes, one long title (cut by the old way), or no season in the name
drama = {'name': 'Some Drama Season 1 Disc 1', 'titles': [{'id': n, 'dur': 2640 + n * 20, 'chapters': 6, 'segs': [], 'bytes': 2e9} for n in range(4)]}
check('drama episodes stay whole', rs.episode_blocks(drama), None)
check('one long title is not blocks', rs.episode_blocks({'name': 'Pokemon Season 9 Disc 1', 'titles': [{'id': 0, 'dur': 10140, 'chapters': 33, 'segs': [], 'bytes': 7e9}]}), None)
check('no season: not blocks', rs.episode_blocks({'name': 'Some Film', 'titles': d2['titles']}), None)

# 'VIZ_OI_Vol3': VIZ's code for Orange Islands disc 3, four videos of 3 episodes each (all the same length)
check('VIZ label', rs.parse_label('VIZ_OI_Vol3'), {'name': 'Pokemon', 'season': 2, 'disc': 3})
check('VIZ label season', rs.get_season('VIZ_OI_Vol3'), 2)
check('other VIZ codes', [rs.parse_label(x)['season'] for x in ('VIZ IL VOL 1', 'VIZ_JJ_Vol2', 'VIZ_JLC_Vol10', 'VIZ_MQ_VOL4')], [1, 3, 4, 5])
check('not every Viz disc', rs.parse_label('Viz Media Sampler')['season'], None)
d3 = {'name': 'VIZ_OI_Vol3', 'titles': [{'id': n, 'dur': x, 'chapters': 12, 'segs': ['1-10'], 'bytes': 1.8e9}
                                         for n, x in enumerate([3923, 3913, 3915, 3920])]}
real_known = rs.known_episode_secs
rs.known_episode_secs = lambda show: None
check('equal Pokémon videos of 3 episodes, no episodes on the NAS yet: still cut', [x['id'] for x in rs.episode_blocks(d3)], [0, 1, 2, 3])
check('equal videos of another show, no episodes on the NAS yet: not cut',
      rs.episode_blocks(dict(d3, name='Some Drama Season 2 Disc 3')), None)
rs.known_episode_secs = lambda show: 1311 if show == 'Pokemon' else None
plan = rs.choose_titles(d3)
check('equal videos of 3 known-length episodes: all four, cut', ([x['id'] for x in plan['titles']], plan.get('split')), ([0, 1, 2, 3], True))
check('a drama disc stays whole even with episodes on the NAS',
      rs.episode_blocks(dict(drama, titles=[dict(x, dur=2640) for x in drama['titles']])), None)
rs.known_episode_secs = real_known
check('known length: no show folder', rs.known_episode_secs('Nothing Here'), None)

# each video is cut into its own files (names don't clash)
import shutil as _sh
stage = os.path.join(tmp, 'stage')
os.makedirs(stage)
rs.chapter_starts = lambda path, timeout=120: ([0.0, 640.0, 1310.0, 1950.0, 2620.0, 3260.0], 3931.0) if '_t01' in path else \
    ([0.0, 650.0, 1308.0, 1960.0, 2616.0, 3270.0, 3925.0, 4580.0], 5233.0)
rs.shutil.which = lambda name: '/usr/bin/' + name


def fake_mkvmerge(cmd, timeout, text=True):
    out, n = cmd[cmd.index('-o') + 1], len(cmd[cmd.index('--split') + 1].split(',')) + 1
    for k in range(1, n + 1):
        open(out.replace('.mkv', '-%03d.mkv' % k), 'wb').write(b'x' * 100)
    return 0, 'ok'


rs.run_proc = fake_mkvmerge
names = []
for tid in (0, 1, 2):
    f = 'Disc2_t%02d.mkv' % tid
    open(os.path.join(stage, f), 'wb').write(b'x' * (400 if tid != 1 else 300))
    names += [x['name'] for x in rs.split_episodes(stage, {'name': f, 'dur': 3931 if tid == 1 else 5233, 'id': tid}, 'Disc2')]
check('11 episode files, 4 + 3 + 4', len(names), 11)
check('no name used twice', len(set(names)), 11)
check('in disc order', names[0].startswith('Disc2_ep-') and names[4].startswith('Disc2_ep1-') and names[7].startswith('Disc2_ep2-'), True)

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

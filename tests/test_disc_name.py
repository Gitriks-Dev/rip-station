#!/usr/bin/env python3
"""VIZ's XY disc 1 calls itself 'Pokemon The Series: XY Disc 1 ok'. The stray 'ok' hid the season, so its one long video
was ripped as a movie called 'Pokemon The' (Dec 15, 2026). The volume label names the season, so it is used instead.
Run: python3 tests/test_disc_name.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-dn-')
for d in ('movies', 'tv', 'home', 'data'):
    os.makedirs(os.path.join(tmp, d))
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=os.path.join(tmp, 'movies'), RS_TV=os.path.join(tmp, 'tv'),
                  RS_HOME=os.path.join(tmp, 'home'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

rs.add_event = lambda *a, **k: None
bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


vol = 'Pokemon The Series_ XY Disc 1'
name = rs.disc_name('Pokemon The Series_ XY Disc 1 ok', vol)
check('XY disc 1 goes by its label', name, vol)
check('label is season 17, disc 1', rs.parse_label(name), {'name': 'Pokemon', 'season': 17, 'disc': 1})
check('a name that names its season is kept', rs.disc_name('Pokemon Disc 3', 'POKEMON_D3'), 'Pokemon Disc 3')
check('a movie keeps its own name', rs.disc_name('The Matrix', 'MATRIX'), 'The Matrix')

# The disc as MakeMKV read it: one 2:50:50 title of 34 chapters (8 episodes of 4 cells, then 2 short ones).
disc = {'name': name, 'titles': [{'id': 0, 'dur': 10250.0, 'chapters': 34, 'bytes': 4.3 * 2**30, 'file': '',
                                  'segs': ['1-4', '5-8', '9-12', '13-16', '17-20', '21-24', '25-28', '29-32', '33', '34']}]}
plan = rs.choose_titles(disc)
check('ripped as a TV show and cut up', (plan or {}).get('type'), 'TV show')
check('cut into episodes', (plan or {}).get('split'), True)
disc['name'] = 'Pokemon The Series_ XY Disc 1 ok'
check('the old name made it a movie', (rs.choose_titles(disc) or {}).get('type'), 'Movie')

# 8 episodes of about 21 min, 4 chapters each, then two short chapters at the end
starts, t = [], 0.0
for ep in range(8):
    for c in range(4):
        starts.append(t)
        t += 320.0
starts += [t, t + 4]
check('cut into 8 episodes', len(rs.episode_groups(starts, 10250.0) or []), 8)

# XY disc 6: the drive gave no label ('DISC'), so only the name with its stray 'ok' is left
check('XY disc 6 with no label', rs.disc_name('Pokemon The Series_ XY Disc 6 ok', 'DISC'), 'Pokemon The Series_ XY Disc 6')
check('disc 6 is season 17, disc 6', rs.parse_label('Pokemon The Series_ XY Disc 6'), {'name': 'Pokemon', 'season': 17, 'disc': 6})
check('a movie name keeps its last word', rs.disc_name('Toy Story 2', 'DISC'), 'Toy Story 2')

# rip_any sends a label-less DVD without copy protection to Home Stuff only as a guess, which the disc's name can undo
import inspect
src = inspect.getsource(rs.rip_disc)
check('rip_disc undoes a home guess for a TV season', 'home and home_guess and get_season' in src, True)
check('rip_any passes the guess', 'home_guess=guess' in inspect.getsource(rs.rip_any), True)

print('all ok' if not bad else '%d FAILED' % bad)
sys.exit(1 if bad else 0)

#!/usr/bin/env python3
"""VIZ's Indigo League set (season 1) leaves out episodes 18, 35, 38 and 65 and puts 52-57 out of order, so its discs
get their episode numbers from a list, not by counting on. Disc 7 is labelled 'Pokemon Disc 8' (Dec 12, 2026).
Episodes filed with the old counting can be renumbered, and the Pokémon Queue follows.
Run: python3 tests/test_indigo_league.py"""
import os, sys, json, tempfile

tmp = tempfile.mkdtemp(prefix='rs-il-')
for d in ('movies', 'tv', 'home', 'data'):
    os.makedirs(os.path.join(tmp, d))
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=os.path.join(tmp, 'movies'), RS_TV=os.path.join(tmp, 'tv'),
                  RS_HOME=os.path.join(tmp, 'home'), RS_UP_LINK_WAIT='0', RS_UP_LINK_TRIES='1')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

rs.add_event = lambda *a, **k: None
rs.after_filed = lambda: None
rs.up_merge = lambda rel, out: 'merged'
bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


sets = rs.POKEMON_DISC_EPISODES[1]
check('78 episodes on 9 discs', (len(sets), sum(len(v) for v in sets.values())), (9, 78))
check('left out of the set', sorted(set(range(1, 83)) - set(e for v in sets.values() for e in v)), [18, 35, 38, 65])
check('episode list text', rs.ep_list_text(sets[7]), '52-53, 58-64')

done6 = set(e for n in range(1, 7) for e in sets[n])
check('disc 7 labelled disc 8, 9 episodes', rs.set_disc_episodes('Pokemon', 1, 8, 9, done6), (7, sets[7]))
check('real disc 8 (8 episodes) after disc 7', rs.set_disc_episodes('Pokemon', 1, 8, 8, done6 | set(sets[7])), (8, sets[8]))
check('disc 2 by its label', rs.set_disc_episodes('Pokemon', 1, 2, 9, set(sets[1])), (2, sets[2]))
check('other seasons count on as before', rs.set_disc_episodes('Pokemon', 2, 1, 9, set()), None)
check('other shows count on as before', rs.set_disc_episodes('Some Show', 1, 2, 9, set()), None)

# While ripping, the page shows the set's disc number, not the label's
sd0 = os.path.join(rs.TV, 'Pokemon', 'Season 01')
os.makedirs(sd0)
for e in sorted(done6):
    open(os.path.join(sd0, 'Pokemon - S01E%02d - 480p DVD.mkv' % e), 'w').write('x')
rows = [{}, {}, {}]
rs.S['disc'] = {'discNo': 8}
rs.EP['ctx'] = {'show': 'Pokemon', 'season': 1, 'disc': 8, 'rows': rows, 'parts': [3, 3, 3], 'names': {'1|52': 'Princess vs. Princess'}}
rs.set_episodes()
check('page: disc number', rs.S['disc']['discNo'], 7)
check('page: episodes', (rs.S['disc']['epRange'], rows[0]['ep']), ('Episodes 52-53, 58-64', 'S01E52, E53, E58'))
check('page: note', rs.S['disc']['epNote'], 'This is disc 7 of the set (its label says disc 8).')
for f in os.listdir(sd0):
    os.remove(os.path.join(sd0, f))
os.rmdir(sd0)

# Filing 'Pokemon Disc 8' (really disc 7) after discs 1-6 are on the NAS with the right numbers
sd = os.path.join(rs.TV, 'Pokemon', 'Season 01')
os.makedirs(sd)
for e in sorted(done6):
    open(os.path.join(sd, 'Pokemon - S01E%02d - 480p DVD.mkv' % e), 'w').write('x')
stage = tempfile.mkdtemp(prefix='rs-stage-', dir=rs.TV)
files = []
for i in range(9):
    open(os.path.join(stage, 'ep%d.mkv' % i), 'w').write('ep')
    files.append({'name': 'ep%d.mkv' % i, 'dur': 1300, 'id': i})
meta = {'label': 'Pokemon Disc 8', 'kind': 'TV show', 'files': files, 'sd': True}
msg = rs.sort_disc(stage, meta, {'baseBytes': 0, 'totalBytes': 1, 'doneBytes': 0, 'done': []})
check('filed message', msg, 'Pokemon season 1: added episodes 52-53, 58-64 (disc 7 of the set)')
check('files of disc 7', sorted(int(f[14:16]) for f in os.listdir(sd) if int(f[14:16]) in sets[7]), sets[7])
check('queued for upscaling', sorted(it['label'] for it in rs.up_data()['items'])[:2], ['Pokemon S01E52', 'Pokemon S01E53'])

# Renumbering what the old counting filed: disc 2 as E10-E18, ... disc 7 as E53-E61
tv2 = tempfile.mkdtemp(prefix='rs-tv2-')
rs.TV = tv2
sd = os.path.join(tv2, 'Pokemon', 'Season 01')
os.makedirs(sd)
rs.UP['data'] = {'paused': False, 'items': [], 'pcs': {}, 'atOnce': 2}
for e in range(1, 62):
    open(os.path.join(sd, 'Pokemon - S01E%02d - 480p DVD.mkv' % e), 'w').write('dvd%d' % e)
    it = rs.up_add(os.path.join(sd, 'Pokemon - S01E%02d - 480p DVD.mkv' % e))
    if e in (18, 30):
        open(os.path.join(sd, 'Pokemon - S01E%02d - 1080p Upscale.mkv' % e), 'w').write('up%d' % e)
        it.update(status='done', out='Pokemon/Season 01/Pokemon - S01E%02d - 1080p Upscale.mkv' % e)
open(os.path.join(sd, 'Pokemon - S01E01-E02 - extra.mkv'), 'w').write('two')
old = list(range(10, 62))
new = [e for n in range(2, 8) for e in sets[n]]
arg = 'Pokemon|1|' + ','.join('%d:%d' % p for p in zip(old, new))
rs.renumber_season(arg)
names = sorted(os.listdir(sd))
check('no temporary names left', [n for n in names if n.startswith('.')], [])
check('E18 file is now E19', open(os.path.join(sd, 'Pokemon - S01E19 - 480p DVD.mkv')).read(), 'dvd18')
check('its upscale moved too', open(os.path.join(sd, 'Pokemon - S01E19 - 1080p Upscale.mkv')).read(), 'up18')
check('E30 upscale is now E31', open(os.path.join(sd, 'Pokemon - S01E31 - 1080p Upscale.mkv')).read(), 'up30')
check('disc 7 first episode (filed as E53) is E52', open(os.path.join(sd, 'Pokemon - S01E52 - 480p DVD.mkv')).read(), 'dvd53')
check('E61 is now E64', open(os.path.join(sd, 'Pokemon - S01E64 - 480p DVD.mkv')).read(), 'dvd61')
check('no file left at a skipped number', [e for e in (18, 35, 38) if os.path.exists(os.path.join(sd, 'Pokemon - S01E%02d - 480p DVD.mkv' % e))], [])
check('two-episode file untouched', os.path.exists(os.path.join(sd, 'Pokemon - S01E01-E02 - extra.mkv')), True)
items = {it['label']: it for it in rs.up_data()['items']}
check('queue follows', items['Pokemon S01E19']['rel'], 'Pokemon/Season 01/Pokemon - S01E19 - 480p DVD.mkv')
check('queue ids unique', len(set(it['id'] for it in rs.up_data()['items'])), 61)
check('up-scan adds nothing twice', rs.up_add(os.path.join(sd, 'Pokemon - S01E19 - 480p DVD.mkv')), None)
check('done item keeps its upscale', items['Pokemon S01E19']['out'], 'Pokemon/Season 01/Pokemon - S01E19 - 1080p Upscale.mkv')
check('queue saved', len(json.load(open(rs.UP_FILE))['items']), 61)

# A clash with a file that isn't moving stops everything before the first rename
open(os.path.join(sd, 'Pokemon - S01E70 - 480p DVD.mkv'), 'w').write('x')
rs.renumber_season('Pokemon|1|64:70')
check('clash: nothing moved', os.path.exists(os.path.join(sd, 'Pokemon - S01E64 - 480p DVD.mkv')), True)

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

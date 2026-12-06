#!/usr/bin/env python3
"""One PC upscaling two Pokémon episodes at the same time: each slot gets its own episode, gets the same one back after
a restart, and the page shows both. Run: python3 tests/test_upscale_slots.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-up-slots-')
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=tmp, RS_TV=os.path.join(tmp, 'tv'), RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


season = os.path.join(rs.TV, 'Pokemon', 'Season 09')
os.makedirs(season)
for n in range(1, 5):
    p = os.path.join(season, 'Pokemon - S09E%02d - 480p DVD.mkv' % n)
    open(p, 'w').write('dvd')
    rs.up_add(p)

tok = 'k' * 64
rs.up_data()['pcs'][tok] = {'name': 'GAMING-PC', 'added': rs.now_str(), 'seen': 0}

a = rs.up_worker('/api/upscale/next', tok, {'name': 'GAMING-PC', 'slot': 1})[1]['item']
b = rs.up_worker('/api/upscale/next', tok, {'name': 'GAMING-PC', 'slot': 2})[1]['item']
check('slot 1 gets E01', a['label'], 'Pokemon S09E01')
check('slot 2 gets E02, not the same one', b['label'], 'Pokemon S09E02')

# A slot that restarts mid-episode gets its own episode back, not the other slot's
check('slot 2 asks again: still E02', rs.up_worker('/api/upscale/next', tok, {'slot': 2})[1]['item']['id'], b['id'])
check('slot 1 asks again: still E01', rs.up_worker('/api/upscale/next', tok, {'slot': 1})[1]['item']['id'], a['id'])
check('an old upscaler (no slot) is slot 1', rs.up_worker('/api/upscale/next', tok, {})[1]['item']['id'], a['id'])
check('nonsense slot is slot 1', rs.up_worker('/api/upscale/next', tok, {'slot': 'x'})[1]['item']['id'], a['id'])

# Both report progress; the page shows both, slot 1 first
rs.up_worker('/api/upscale/progress', tok, {'id': b['id'], 'pct': 40, 'fps': 30, 'pc': {'gpu': 88}})
rs.up_worker('/api/upscale/progress', tok, {'id': a['id'], 'pct': 20, 'fps': 31})
pub = rs.up_public()
check('two working', pub['working'], 2)
check('both shown', [(c['label'], c['slot'], c['pct']) for c in pub['currents']], [('Pokemon S09E01', 1, 20.0), ('Pokemon S09E02', 2, 40.0)])
check('current is still the first one (older pages)', pub['current']['label'], 'Pokemon S09E01')
check('PC load shown with each', pub['currents'][1]['hw'], {'gpu': 88.0})

# Pause sends both back; resume hands them out again
rs.handle_cmd('up-pause', '')
check('pause stops slot 2 too', rs.up_worker('/api/upscale/progress', tok, {'id': b['id'], 'pct': 41})[1], {'go': False})
rs.handle_cmd('up-resume', '')
a2 = rs.up_worker('/api/upscale/next', tok, {'slot': 1})[1]['item']
b2 = rs.up_worker('/api/upscale/next', tok, {'slot': 2})[1]['item']
check('after resume: two different episodes', a2['id'] != b2['id'], True)
check('nothing shown twice', len({c['id'] for c in rs.up_public()['currents']}), 2)

# "Episodes at once" on the page: 1 while playing games stops slot 2 right away and keeps it idle
check('default is 2 at once', rs.up_public()['atOnce'], 2)
rs.handle_cmd('up-atonce', '1')
check('setting saved', rs.up_public()['atOnce'], 1)
check('slot 2 told to stop now', rs.up_worker('/api/upscale/progress', tok, {'id': b2['id'], 'pct': 50})[1], {'go': False})
check('its episode waits again', rs.up_find(b2['id'])['status'], 'waiting')
check('slot 1 keeps going', rs.up_worker('/api/upscale/progress', tok, {'id': a2['id'], 'pct': 50})[1], {'go': True})
r = rs.up_worker('/api/upscale/next', tok, {'slot': 2})[1]
check('slot 2 gets nothing and is told why', (r['item'], r.get('slotOff'), r['atOnce']), (None, True, 1))
check('the PC hears the setting', rs.up_worker('/api/upscale/hello', tok, {'name': 'GAMING-PC'})[1].get('atOnce'), 1)
rs.handle_cmd('up-atonce', '3')
check('3 at once: slot 3 gets an episode', bool(rs.up_worker('/api/upscale/next', tok, {'slot': 3})[1]['item']), True)
rs.handle_cmd('up-atonce', '9')
check('nonsense is ignored', rs.up_public()['atOnce'], 3)

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

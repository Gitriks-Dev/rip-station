#!/usr/bin/env python3
"""Season discs that print the season's name instead of its number ('Pokemon Johto Champions D1' is season 4, disc 1)
are TV shows, and a disc that was filed as a movie by mistake can be filed as its episodes.
Run: python3 tests/test_named_seasons.py"""
import os, sys, json, tempfile, time

tmp = tempfile.mkdtemp(prefix='rs-named-')
for d in ('movies', 'tv', 'home', 'data'):
    os.makedirs(os.path.join(tmp, d))
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=os.path.join(tmp, 'movies'), RS_TV=os.path.join(tmp, 'tv'),
                  RS_HOME=os.path.join(tmp, 'home'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


# 1. Labels
for label, want in [
    ('Pokemon Johto Champions D1', {'name': 'Pokemon', 'season': 4, 'disc': 1}),
    ('POKEMON_JOHTO_CHAMPIONS_D2', {'name': 'Pokemon', 'season': 4, 'disc': 2}),
    ('Pokemon Johto Journeys Disc 3', {'name': 'Pokemon', 'season': 3, 'disc': 3}),
    ('Pokemon Orange Islands D1', {'name': 'Pokemon', 'season': 2, 'disc': 1}),
    ('Pokemon Indigo League D10', {'name': 'Pokemon', 'season': 1, 'disc': 10}),
    ('Pokemon Master Quest D4', {'name': 'Pokemon', 'season': 5, 'disc': 4}),
    ('Pokemon Advanced D1', {'name': 'Pokemon', 'season': 6, 'disc': 1}),
    ('Pokemon Advanced Challenge D1', {'name': 'Pokemon', 'season': 7, 'disc': 1}),
    ('Pokémon DP Battle Dimension D2', {'name': 'Pokémon', 'season': 11, 'disc': 2}),
    ('Pokemon Black & White D1', {'name': 'Pokemon', 'season': 14, 'disc': 1}),
    ('Pokemon Sun & Moon D1', {'name': 'Pokemon', 'season': 20, 'disc': 1}),
    ('Pokemon Season 9 Disc 1', {'name': 'Pokemon', 'season': 9, 'disc': 1}),        # numbers still win
    ('Pokemon S8 Advanced Battle D1', {'name': 'Pokemon', 'season': 8, 'disc': 1}),  # filed as a movie in 24.10.1
    ('POKEMON_S8_ADVANCED_BATTLE_D2', {'name': 'Pokemon', 'season': 8, 'disc': 2}),
    ('Pokemon S9 Battle Frontier Disc 3', {'name': 'Pokemon', 'season': 9, 'disc': 3}),
    ('Star Wars S1 Remastered', {'name': 'Star Wars S1 Remastered', 'season': None, 'disc': None}),  # no disc number: not a season
    ('Pokemon Horizons Season 1 Disc 1', {'name': 'Pokemon Horizons', 'season': 1, 'disc': 1}),
    ('Pokemon The First Movie', {'name': 'Pokemon The First Movie', 'season': None, 'disc': None}),
    ('Johto Champions D1', {'name': 'Johto Champions D1', 'season': None, 'disc': None}),  # no show name: not guessed
]:
    check('label %r' % label, rs.parse_label(label), want)
check('get_season names', rs.get_season('Pokemon Johto Champions D1'), 4)
check('get_season S8 and a name', rs.get_season('Pokemon S8 Advanced Battle D1'), 8)
check('a film is no season', rs.get_season('Pokemon The Movie 2000'), None)

# 2. Picking: a named season disc with one long title is a TV show to cut up
long_t = {'id': 0, 'dur': 10271.0, 'chapters': 33, 'segs': [], 'bytes': 6.7 * 2**30, 'file': ''}
plan = rs.choose_titles({'name': 'Pokemon Johto Champions D1', 'titles': [long_t]})
check('Johto disc plan', (plan['type'], plan.get('split')), ('TV show', True))
plan = rs.choose_titles({'name': 'Pokemon S8 Advanced Battle D1', 'titles': [dict(long_t)]})
check('Advanced Battle disc plan', (plan['type'], plan.get('split')), ('TV show', True))

# 3. Two discs filed as movies by mistake are filed as season 4 episodes 1-8 and 9-16, in order
ep = [300, 410, 330, 230]


def chapters(*lens):
    starts, t = [], 0.0
    for x in lens:
        starts.append(t)
        t += x
    return starts, t


starts, total = chapters(*([25] + ep * 8))
rs.chapter_starts = lambda path, timeout=120: (starts, total)
rs.shutil.which = lambda name: '/usr/bin/' + name


def fake_mkvmerge(cmd, timeout, text=True):
    out = cmd[cmd.index('-o') + 1]
    for n in range(1, 9):
        open(out.replace('.mkv', '-%03d.mkv' % n), 'wb').write(b'x' * 100)
    return 0, 'ok'


rs.run_proc = fake_mkvmerge
rs.is_sd_file = lambda path, meta=None: True
rs.get_poster = lambda *a, **k: None
rs.after_filed = lambda *a, **k: None
for n in (1, 2):
    d = os.path.join(rs.MOVIES, 'Pokemon Johto Champions D%d' % n)
    os.makedirs(d)
    open(os.path.join(d, 'Pokemon Johto Champions D%d.mkv' % n), 'wb').write(b'x' * 800)

rs.movie_to_tv('Pokemon Johto Champions D1|Pokemon Johto Champions D2')
check('movie folders gone', sorted(os.listdir(rs.MOVIES)), [])
stages = []
while not rs.SORT_Q.empty():
    stages.append(rs.SORT_Q.get())
check('both queued, disc 1 first', [os.path.basename(s) for s in stages], ['Pokemon Johto Champions D1', 'Pokemon Johto Champions D2'])
meta = json.load(open(os.path.join(stages[0], 'job.json')))
check('job is a TV show of 8 episodes', (meta['kind'], len(meta['files'])), ('TV show', 8))
for st in stages:
    m = rs.read_job(st)
    rs.sort_disc(st, m, {'baseBytes': 0, 'doneBytes': 0, 'totalBytes': 1, 'done': []})
season = os.path.join(rs.TV, 'Pokemon', 'Season 04')
files = sorted(os.listdir(season))
check('16 episodes in season 4', len(files), 16)
check('first and last', (files[0], files[-1]), ('Pokemon - S04E01 - 480p DVD.mkv', 'Pokemon - S04E16 - 480p DVD.mkv'))
check('all 16 in the Pokémon Queue', len(rs.up_data()['items']), 16)

# 4. A name without a season is refused and left where it is
d = os.path.join(rs.MOVIES, 'Some Film')
os.makedirs(d)
open(os.path.join(d, 'Some Film.mkv'), 'wb').write(b'x')
rs.movie_to_tv('Some Film')
check('a real film stays in Movies', os.path.exists(os.path.join(d, 'Some Film.mkv')), True)

# 5. Labels with only the season's name and a volume number (Dec 7: 'Black & White V1' was filed as a movie)
for label, want in [('Black & White V1', ('Pokemon', 14, 1)), ('Black & White V2', ('Pokemon', 14, 2)),
                    ('Black and White Vol 3', ('Pokemon', 14, 3)), ('Rival Destinies V2', ('Pokemon', 15, 2)),
                    ('Diamond & Pearl D4', ('Pokemon', 10, 4)), ('XY Kalos Quest Disc 1', ('Pokemon', 18, 1))]:
    info = rs.parse_label(label)
    check('%s -> season/disc' % label, (info['name'], info['season'], info['disc']), want)
    check('%s -> get_season' % label, rs.get_season(label), want[1])
for label in ('Black & White', 'Black Panther V1', 'Pirates of the Caribbean D1', 'Black & White Movie V1'):
    check('%s is not a Pokémon season' % label, rs.label_alias(label), None)

# 6. VIZ XY Kalos Quest labels ("XY Kalos" = season 18) with a '#hex' tag after the disc number (Dec 9, 2026)
for label, want in [('Pokémon The Series_ XY Kalos D1#6CFA', ('Pokemon', 18, 1)),
                    ('Pokémon The Series_ XY Kalos D4', ('Pokemon', 18, 4)),
                    ('Pokémon The Series_ XY Kalos Quest D2#0A1B', (None, 18, 2))]:
    p = rs.parse_label(label)
    got = (p['name'] if want[0] else None, p['season'], p['disc'])
    check('label %r' % label, got, want)
    check('season of %r' % label, rs.get_season(label), want[1])
check('tag removed', rs.clean_label('Pokémon The Series_ XY Kalos D1#6CFA'), 'Pokémon The Series_ XY Kalos D1')
check('a real # in a name stays', rs.clean_label('Pirates #1 D1'), 'Pirates #1 D1')

# 7. The VIZ Indigo League set reads only 'Pokemon Disc 1' (Dec 11, 2026): season 1, and its three videos of
#    3 episodes each are cut into 9 episodes instead of being filed as episodes 1-3.
for label, want in [('Pokemon Disc 1', ('Pokemon', 1, 1)), ('POKEMON_DISC_9', ('Pokemon', 1, 9)),
                    ('Pokémon D3', ('Pokemon', 1, 3))]:
    p = rs.parse_label(label)
    check('label %r' % label, (p['name'], p['season'], p['disc']), want)
    check('season of %r' % label, rs.get_season(label), want[1])
check('a named set is not season 1', rs.get_season('Pokemon Season 20 Disc 1'), 20)
il = {'name': 'Pokemon Disc 1', 'titles': [
    {'id': 0, 'dur': 3896, 'chapters': 9, 'segs': ['1', '2-3', '4'], 'bytes': 2.5e9},
    {'id': 1, 'dur': 3895, 'chapters': 9, 'segs': ['1', '2-3', '4'], 'bytes': 2.5e9},
    {'id': 2, 'dur': 4073, 'chapters': 10, 'segs': ['1', '2-3', '4'], 'bytes': 2.6e9}]}
real_known = rs.known_episode_secs
rs.known_episode_secs = lambda show: 1290 if show == 'Pokemon' else None
plan = rs.choose_titles(il)
check('Indigo League disc 1: three videos cut into episodes', (plan['split'], [t['id'] for t in plan['titles']]), (True, [0, 1, 2]))
rs.known_episode_secs = real_known
# 8. ...even when the episodes already on the NAS give no usable length (24.14.3 still ripped them as 3 episodes)
for known in (None, 1500):
    rs.known_episode_secs = lambda show, k=known: k
    plan = rs.choose_titles(il)
    check('Indigo League disc 1, NAS length %r: cut into episodes' % known, (plan.get('split'), [t['id'] for t in plan['titles']]), (True, [0, 1, 2]))
    check('Indigo League disc 1, NAS length %r: 9 episodes' % known, [max(1, round(t['dur'] / rs.EP_SPLIT_TYPICAL)) for t in plan['titles']], [3, 3, 3])
rs.known_episode_secs = lambda show: None
check('a drama with equal 65-min episodes stays whole', rs.episode_blocks(dict(il, name='Some Drama Season 1 Disc 1')), None)
rs.known_episode_secs = real_known

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

#!/usr/bin/env python3
"""The TV Shows side of the Ripping Library: each Pokémon season set with how many of its discs are ripped (from the
history, or from the episodes on the NAS), its DVD cover, and the other shows' seasons. Run: python3 tests/test_tv_library.py"""
import io, json, os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-tvlib-')
tv = os.path.join(tmp, 'tv')
data = os.path.join(tmp, 'data')
os.makedirs(os.path.join(data, 'posters'))


def touch(*parts):
    p = os.path.join(tv, *parts)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, 'w').close()


for e in range(1, 35):                                   # Orange Islands: all 34 episodes, in DVD and 1080p versions
    touch('Pokemon', 'Season 02', 'Pokemon - S02E%02d - 480p DVD.mkv' % e)
    touch('Pokemon', 'Season 02', 'Pokemon - S02E%02d.mkv' % e)
for e in range(1, 17):                                   # Battle Dimension: discs 1-2
    touch('Pokemon', 'Season 11', 'Pokemon - S11E%02d - 480p DVD.mkv' % e)
for e in range(1, 27, 2):                                # Battle Frontier: 26 episodes in two-episode files, no history
    touch('Pokemon', 'Season 09', 'Pokemon - S09E%02d-E%02d - 480p DVD.mkv' % (e, e + 1))
touch('Pokémon', 'Season 16', 'Pokémon - S16E01 - 480p DVD.mkv')  # an accented folder left from before 24.12.2
touch('Avatar The Last Airbender (2005)', 'Season 01', 'Avatar The Last Airbender - S01E01.mkv')
touch('Avatar The Last Airbender (2005)', 'Season 01', 'Avatar The Last Airbender - S01E02.mkv')
touch('Avatar The Last Airbender (2005)', 'extras.txt')
os.makedirs(os.path.join(tv, '.ripstation'))
os.makedirs(os.path.join(tv, 'Empty Show', 'Season 01'))

rows = [
    {'kind': 'copy', 'label': 'Pokemon Orange Islands Disc 1', 'text': 'Pokemon season 2: added episodes 1-11 (6 GB in 00:10)'},
    {'kind': 'copy', 'label': 'Pokemon Orange Islands Disc 2', 'text': 'Pokemon season 2: added episodes 12-12 (1 GB in 00:10)'},
    {'kind': 'copy', 'label': 'Pokemon Orange Islands Disc 2', 'text': 'Pokemon season 2: added episodes 12-22 (6 GB in 00:10)'},
    {'kind': 'copy', 'label': 'VIZ_OI_Vol3', 'text': 'Pokemon season 2: added episodes 23-34 (6 GB in 00:10)'},
    {'kind': 'copy', 'label': 'Pokemon Season 11 Disc 1', 'text': 'Pokemon season 11: added episodes 1-8 (6 GB in 00:10)'},
    {'kind': 'copy', 'label': 'Pokemon Season 11 Disc 2', 'text': 'Pokemon season 11: added episodes 9-16 (6 GB in 00:10)'},
    {'kind': 'copy', 'label': 'Pokemon Johto Champions D1', 'text': 'Added movie: Pokemon Johto Champions D1 (6.7 GB in 00:00)'},
    {'kind': 'error', 'label': 'Pokemon S8 Advanced Battle D1', 'text': 'Pokemon season 8: added episodes 1-9'},
]
with open(os.path.join(data, 'history.jsonl'), 'w') as f:
    for r in rows:
        f.write(json.dumps(r) + '\n')

os.environ.update(RS_DATA=data, RS_MOVIES=tmp, RS_TV=tv, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


lib = rs.tv_library(force=True)
names = [s['name'] for s in lib['shows']]
check('shows: Pokémon first, empty shows left out', names, ['Pokémon', 'Avatar The Last Airbender'])
poke = {x['season']: x for x in lib['shows'][0]['seasons']}
check('Pokemon and Pokémon folders are one show, episodes from both', poke[16]['have'], 1)
check('all 25 seasons', sorted(poke), list(range(1, 26)))
check('season 2: 3 of 3 discs (disc 2 filed twice counts once)', (poke[2]['ripped'], poke[2]['discs']), (3, 3))
check('season 2: 34 of 34 episodes (two versions count once)', (poke[2]['have'], poke[2]['episodes']), (34, 34))
check('season 11: 2 of 7 discs', (poke[11]['ripped'], poke[11]['discs']), (2, 7))
check('season 9 without history: estimated from 26 of 47 episodes', (poke[9]['ripped'], poke[9]['have']), (3, 26))
check('season 4: a disc filed as a movie does not count', poke[4]['ripped'], 0)
check('season 8: an error row does not count', poke[8]['ripped'], 0)
check('season 1 set: 9 discs, 78 episodes', (poke[1]['discs'], poke[1]['episodes']), (9, 78))
check('season name', poke[11]['title'], 'Diamond & Pearl: Battle Dimension')
check('cover link', poke[25]['cover'], '/seasoncover/pokemon/25')
check('all 25 sets hold 150 discs', sum(x['discs'] for x in poke.values()), 150)
av = lib['shows'][1]['seasons']
check('Avatar: one season with 2 episodes and its book name', [(x['season'], x['have'], x['title']) for x in av], [(1, 2, 'Book One: Water')])

# each season's picture and sound (24.17.0), from Jellyfin's episodes
def ep(show, season, rng, *audio):
    st = [{'Type': 'Video', 'VideoRangeType': rng}] + [{'Type': 'Audio', 'Codec': c, 'Profile': pr, 'Channels': n} for c, pr, n in audio]
    return {'SeriesName': show, 'ParentIndexNumber': season, 'MediaStreams': st}
ma = ('dts', 'DTS-HD MA', 6)
eps = [ep('Avatar: The Last Airbender', 1, 'HDR10', ma), ep('Avatar: The Last Airbender', 1, 'HDR10', ma),
       ep('Avatar: The Last Airbender', 1, 'SDR', ('ac3', '', 6)),
       ep('Pokémon', 2, 'SDR', ('ac3', '', 2)), ep('Pokémon', 2, 'DOVIWithHDR10', ('ac3', '', 2)),
       {'SeriesName': 'Pokémon', 'ParentIndexNumber': None, 'MediaStreams': []}]
fm = rs.season_formats(eps)
check('season picture: what most episodes have', fm[('avatarthelastairbender', 1)]['picture'], 'HDR10')
check('season sound: a format at least half the episodes have', fm[('avatarthelastairbender', 1)]['sound'], [{'f': 'dtshd', 'ch': '5.1'}])
check('a tie goes to the better picture, plain sound left out', fm[('pokemon', 2)], {'picture': 'Dolby Vision', 'sound': []})
check('episodes with no season are skipped', sorted(fm), [('avatarthelastairbender', 1), ('pokemon', 2)])
real = rs.jf_season_formats
rs.jf_season_formats = lambda: fm
lib2 = rs.tv_library(force=True)
rs.jf_season_formats = real
p2 = {x['season']: x for x in lib2['shows'][0]['seasons']}
check('Pokémon season 2 gets its picture', p2[2]['picture'], 'Dolby Vision')
check('a season Jellyfin knows nothing about: nothing', (p2[3]['picture'], p2[3]['sound']), ('', []))
check('Avatar season 1 gets picture and sound', (lib2['shows'][1]['seasons'][0]['picture'], lib2['shows'][1]['seasons'][0]['sound']), ('HDR10', [{'f': 'dtshd', 'ch': '5.1'}]))

# the cover is fetched once, then kept
asked = []


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


png = b'\x89PNG\r\n\x1a\n' + b'x' * 5000


def fake_open(req, timeout=None):
    asked.append(req.full_url)
    return Resp(png)


rs.urllib.request.urlopen = fake_open
got = rs.season_cover_file(11)
check('cover saved as a PNG', got and got[1], 'image/png')
check('cover asked from Bulbagarden Archives', asked[0].startswith('https://archives.bulbagarden.net/media/upload/6/60/'), True)
rs.season_cover_file(11)
check('kept, not fetched again', len(asked), 1)
check('no cover for season 26', rs.season_cover_file(26), None)


def broken(req, timeout=None):
    asked.append(req.full_url)
    raise OSError('timed out')


rs.urllib.request.urlopen = broken
check('fetch fails: no cover', rs.season_cover_file(5), None)
rs.season_cover_file(5)
check('after a failure, not asked again right away', len(asked), 2)

# a big cover is kept as a small JPEG (needs ffmpeg)
import shutil, subprocess  # noqa: E402
if shutil.which('ffmpeg'):
    big = os.path.join(data, 'big.png')
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'nullsrc=s=1100x1550,geq=random(1)*255:128:128', '-frames:v', '1', big], check=True)
    rs.urllib.request.urlopen = lambda req, timeout=None: Resp(open(big, 'rb').read())
    before = os.path.getsize(big)
    got = rs.season_cover_file(20)
    check('big cover made a JPEG', got and got[1], 'image/jpeg')
    check('and much smaller', os.path.getsize(got[0]) < before / 3, True)
    shutil.copy(big, os.path.join(data, 'posters', 'pokemon-season-21.img'))   # one 24.13.0 kept at full size
    got = rs.season_cover_file(21)
    check('a cover kept at full size is shrunk too', (got[1], os.path.getsize(got[0]) < before / 3), ('image/jpeg', True))
else:
    print('skip shrinking (no ffmpeg)')

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

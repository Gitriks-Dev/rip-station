#!/usr/bin/env python3
"""A TV season disc shows that season's own poster (Pokémon Season 9 is Battle Frontier), not the show's latest one.
Run: python3 tests/test_season_poster.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-season-poster-')
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


# What TVmaze answered on Dec 6, 2026 (trimmed)
SHOW = {'id': 590, 'name': 'Pokémon', 'image': {'original': 'https://static.tvmaze.com/show-journeys.jpg'}}
SEASONS = [{'number': 1, 'name': 'Indigo League', 'image': {'original': 'https://static.tvmaze.com/s1.jpg'}},
           {'number': 9, 'name': 'Battle Frontier', 'image': {'original': 'https://static.tvmaze.com/s9.jpg'}},
           {'number': 10, 'name': 'Diamond and Pearl', 'image': None}]
asked = []


def fake_http_json(url, timeout=None):
    asked.append(url)
    return SEASONS if '/seasons' in url else SHOW


rs.http_json = fake_http_json
check('season 9 poster', rs.tv_poster_url('Pokemon', 9), 'https://static.tvmaze.com/s9.jpg')
check('asked for the seasons of show 590', any(u.endswith('/shows/590/seasons') for u in asked), True)
check('season without a picture: the show poster', rs.tv_poster_url('Pokemon', 10), 'https://static.tvmaze.com/show-journeys.jpg')
check('unknown season: the show poster', rs.tv_poster_url('Pokemon', 30), 'https://static.tvmaze.com/show-journeys.jpg')
asked.clear()
check('no season given: the show poster', rs.tv_poster_url('Pokemon'), 'https://static.tvmaze.com/show-journeys.jpg')
check('no season lookup without a season', any('/seasons' in u for u in asked), False)


def broken(url, timeout=None):
    if '/seasons' in url:
        raise OSError('timed out')
    return SHOW


rs.http_json = broken
check('season lookup fails: the show poster', rs.tv_poster_url('Pokemon', 9), 'https://static.tvmaze.com/show-journeys.jpg')

# Pokémon season discs show the season set's DVD cover (the Library's), not a picture looked up by the label.
# A "Black & White V2" movie poster saved while the disc was still taken for a movie must not stick.
os.makedirs(rs.POSTERS, exist_ok=True)
cover = os.path.join(rs.POSTERS, 'pokemon-season-14.img')
with open(cover, 'wb') as f:
    f.write(b'\xff\xd8\xff\xe0' + b'x' * 3000)
with open(os.path.join(rs.POSTERS, rs.safe_name('Black & White V2') + '.jpg'), 'wb') as f:
    f.write(b'wrong movie poster')
rs.http_json = lambda url, timeout=None: (_ for _ in ()).throw(AssertionError('no web lookup for a Pokémon season'))
check('Pokémon S14 disc: the season 14 cover', rs.get_poster('Pokemon', 'TV show', 'Black & White V2', 14), 'pokemon-season-14.jpg')
check('accented name too', rs.get_poster('Pokémon', 'TV show', 'Pokémon Season 14 Disc 1', 14), 'pokemon-season-14.jpg')
with open(os.path.join(rs.POSTERS, 'pokemon-season-14.jpg'), 'rb') as f:
    check('cover copied as the poster', f.read(4), b'\xff\xd8\xff\xe0')
check('a movie keeps its label poster', rs.get_poster('Black & White V2', 'Movie', 'Black & White V2'), rs.safe_name('Black & White V2') + '.jpg')
# another show's season disc: kept by show and season, not by label
with open(os.path.join(rs.POSTERS, rs.safe_name('Avatar season 2') + '.jpg'), 'wb') as f:
    f.write(b'avatar s2')
check('other show: poster kept by show and season', rs.get_poster('Avatar', 'TV show', 'Black & White V2', 2), rs.safe_name('Avatar season 2') + '.jpg')

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

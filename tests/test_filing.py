#!/usr/bin/env python3
"""Filing checks: a remake from another year is a different film; a real duplicate is still caught.
Run: python3 tests/test_filing.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-filing-')
movies = os.path.join(tmp, 'movies')
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=movies, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

for folder in ('How to Train Your Dragon (2010)', 'Top Gun (1986)', 'Cars'):
    os.makedirs(os.path.join(movies, folder))
    open(os.path.join(movies, folder, folder + '.mkv'), 'w').write('x')
os.makedirs(os.path.join(movies, 'Empty Movie (2001)'))

checks = [
    ('How to Train Your Dragon', 2025, None),                               # live-action remake: different film
    ('How to Train Your Dragon', 2010, 'How to Train Your Dragon (2010)'),  # same film again: duplicate
    ('How to Train Your Dragon', None, 'How to Train Your Dragon (2010)'),  # year unknown: treat as duplicate
    ('Top Gun', 1986, 'Top Gun (1986)'),
    ('Top Gun', 2022, None),
    ('Cars', 2006, 'Cars'),                                                 # folder without a year: duplicate
    ('Empty Movie', 2001, None),                                            # empty folders don't count
    ('Not There', 1999, None),
]
# Accents: a 'Pokémon' disc belongs in the existing 'Pokemon' show folder (Dec 7, season 16 disc 1)
os.makedirs(os.path.join(movies, 'Pokemon', 'Season 11'))
open(os.path.join(movies, 'Pokemon', 'Season 11', 'Pokemon - S11E01.mkv'), 'w').write('x')
checks += [('Pokémon', None, 'Pokemon'), ('POKÉMON', None, 'Pokemon'), ('Pokemon', None, 'Pokemon')]
bad = 0
for name, year, want in checks:
    got = rs.find_folder(movies, name, year)
    ok = got == want
    bad += not ok
    print('%s %s (%s) -> %r, want %r' % ('ok  ' if ok else 'FAIL', name, year, got, want))

# End to end: the live-action disc whose own title carries the year, with no year from the lookup
# (the Nov 16 case). It must be filed into its own (2025) folder next to the 2010 one.
rs.add_event = lambda *a, **k: None
rs.own_like = lambda *a, **k: None
cases = [
    ({'label': 'How to Train Your Dragon (2025)', 'kind': 'Movie'}, 'How to Train Your Dragon (2025)/How to Train Your Dragon (2025).mkv'),
    ({'label': 'Top Gun', 'kind': 'Movie', 'year': 2022}, 'Top Gun (2022)/Top Gun (2022).mkv'),
]
for meta, want in cases:
    stage = tempfile.mkdtemp(prefix='rs-stage-', dir=movies)
    open(os.path.join(stage, 't00.mkv'), 'w').write('movie')
    meta.update(files=[{'name': 't00.mkv', 'dur': 7500, 'id': 0}])
    job = {'baseBytes': 0, 'totalBytes': 5, 'doneBytes': 0, 'done': []}
    try:
        rs.sort_disc(stage, meta, job)
        ok = os.path.isfile(os.path.join(movies, want))
        err = ''
    except Exception as e:
        ok, err = False, str(e)
    bad += not ok
    print('%s filing %r -> %s %s' % ('ok  ' if ok else 'FAIL', meta['label'], want, err))
# The same film again is still refused
stage = tempfile.mkdtemp(prefix='rs-stage-', dir=movies)
open(os.path.join(stage, 't00.mkv'), 'w').write('movie')
try:
    rs.sort_disc(stage, {'label': 'How to Train Your Dragon (2010)', 'kind': 'Movie',
                         'files': [{'name': 't00.mkv', 'dur': 5900, 'id': 0}]}, {'baseBytes': 0, 'totalBytes': 5, 'done': []})
    print('FAIL second copy of the 2010 film was filed'); bad += 1
except RuntimeError as e:
    print('ok   second copy refused: %s' % e)
print('split_year:', rs.split_year('How to Train Your Dragon (2025)'), rs.split_year('Death Race 2000'), rs.split_year('Blade Runner (2049)'))
sys.exit(1 if bad else 0)

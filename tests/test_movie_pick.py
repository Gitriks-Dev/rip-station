#!/usr/bin/env python3
"""'Not this movie?': the automatic match skips films still in cinemas and prefers the same title; your own pick
names the folder, sets the year and is remembered for the disc. Run: python3 tests/test_movie_pick.py"""
import os, sys, json, datetime, tempfile

tmp = tempfile.mkdtemp(prefix='rs-pick-')
movies = os.path.join(tmp, 'movies')
os.makedirs(movies)
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=movies, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

rs.own_like = lambda *a, **k: None
bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


today = datetime.date(2026, 12, 5)
# What Jellyfin's film search gave for "The Hunger Games" on Dec 5, 2026: the newest film first
hunger = [
    {'Name': 'The Hunger Games: Sunrise on the Reaping', 'ProductionYear': 2026, 'PremiereDate': '2026-11-18T00:00:00.0000000Z'},
    {'Name': 'The Hunger Games', 'ProductionYear': 2012, 'PremiereDate': '2012-03-12T00:00:00.0000000Z'},
    {'Name': 'The Hunger Games: Catching Fire', 'ProductionYear': 2013, 'PremiereDate': '2013-11-15T00:00:00.0000000Z'},
]
check('Hunger Games disc', (rs.pick_result(hunger, 'Hunger Games', today=today) or {}).get('ProductionYear'), 2012)
check('The Hunger Games disc', (rs.pick_result(hunger, 'The Hunger Games', today=today) or {}).get('ProductionYear'), 2012)
check('year known', (rs.pick_result(hunger, 'Catching Fire', 2013, today=today) or {}).get('ProductionYear'), 2013)
check('vague title: first one already on disc', (rs.pick_result(hunger, 'THG', today=today) or {}).get('ProductionYear'), 2012)
check('only an unreleased film', rs.pick_result(hunger[:1], 'Sunrise', today=today), None)
check('in cinemas 2 weeks', rs.on_disc_yet(hunger[0], today), False)
check('out 3 months', rs.on_disc_yet({'PremiereDate': '2026-09-01'}, today), True)
check('no date, older year', rs.on_disc_yet({'ProductionYear': 2019}, today), True)

check('folder name', rs.title_name('The Hunger Games: Mockingjay – Part 1'), 'The Hunger Games - Mockingjay - Part 1')
check('folder name bad chars', rs.title_name('What/If? <Movie>'), 'What If Movie')
check('slash between words', rs.title_name('Face/Off'), 'Face Off')
check('id tag', rs.id_tag({'name': 'Face Off', 'tmdb': '754'}), ' [tmdbid-754]')
check('no id tag without a tmdb id', rs.id_tag({'name': 'Face Off', 'tmdb': ''}), '')
check('no id tag without a pick', rs.id_tag(None), '')
check('id tag ignored when matching folders', rs.norm('Face Off (1997) [tmdbid-754]'), rs.norm('Face Off'))

# Filing with your pick: the disc label says only 'MOCKINGJAY', the pick names it
stage = os.path.join(movies, rs.STAGE_DIR, 'MOCKINGJAY')
os.makedirs(stage)
open(os.path.join(stage, 't00.mkv'), 'w').write('movie')
meta = {'label': 'MOCKINGJAY', 'kind': 'Movie', 'year': 1999, 'files': [{'name': 't00.mkv', 'dur': 7400, 'id': 0}],
        'pick': {'name': 'The Hunger Games: Mockingjay – Part 1', 'year': 2014}}
msg = rs.sort_disc(stage, meta, {'baseBytes': 0, 'totalBytes': 5, 'doneBytes': 0, 'done': []})
want = 'The Hunger Games - Mockingjay - Part 1 (2014)'
check('filed by pick', os.path.isfile(os.path.join(movies, want, want + '.mkv')), True)
check('filed message', msg, 'Added movie: ' + want)

# Face/Off (Dec 18, 2026): picked on the page, it was filed as 'FaceOff (1997)' and Jellyfin matched
# 'Mighty Ducks the Movie: The First Face-Off' (1997). The folder now keeps the space and carries the TMDB id.
stage = os.path.join(movies, rs.STAGE_DIR, 'FACEOFF')
os.makedirs(stage)
open(os.path.join(stage, 't00.mkv'), 'w').write('movie')
meta = {'label': 'FACEOFF', 'kind': 'Movie', 'files': [{'name': 't00.mkv', 'dur': 8300, 'id': 0}],
        'pick': {'name': 'Face/Off', 'year': 1997, 'tmdb': '754'}}
msg = rs.sort_disc(stage, meta, {'baseBytes': 0, 'totalBytes': 5, 'doneBytes': 0, 'done': []})
check('Face/Off filed with its TMDB id', os.path.isfile(os.path.join(movies, 'Face Off (1997) [tmdbid-754]', 'Face Off (1997).mkv')), True)
check('Face/Off message', msg, 'Added movie: Face Off (1997)')
check('Face/Off folder found again', rs.find_folder(movies, 'Face Off', 1997), 'Face Off (1997) [tmdbid-754]')
check('Face/Off in the folder list', [x for x in rs.folder_library() if x['name'] == 'Face Off'][0]['year'], 1997)

# Picking for the disc in the drive
rs.S['phase'] = 'ripping'
rs.S['disc'] = {'name': 'HUNGER_GAMES', 'label': 'HUNGER_GAMES', 'kind': 'Movie', 'poster': 'HUNGER_GAMES.jpg'}
err = rs.set_pick(json.dumps({'target': 'disc', 'name': 'The Hunger Games', 'year': 2012, 'tmdb': '70160',
                              'poster': 'https://evil.example.com/x.jpg'}))
check('pick for the disc', err, '')
check('disc pick', {k: rs.S['disc']['pick'][k] for k in ('name', 'year', 'tmdb')}, {'name': 'The Hunger Games', 'year': 2012, 'tmdb': '70160'})
check('poster from another site refused', rs.S['disc']['poster'], 'HUNGER_GAMES.jpg')
check('remembered for the label', (rs.saved_pick('HUNGER_GAMES') or {}).get('year'), 2012)
check('empty name refused', bool(rs.set_pick(json.dumps({'target': 'disc', 'name': ' : '}))), True)
rs.S['disc']['kind'] = 'TV show'
check('TV disc refused', bool(rs.set_pick(json.dumps({'target': 'disc', 'name': 'Avatar'}))), True)
rs.S['phase'] = 'waiting'
check('no disc refused', bool(rs.set_pick(json.dumps({'target': 'disc', 'name': 'Avatar'}))), True)

# Picking for a disc that couldn't be filed (Needs review): it is filed again under the new name
stage = os.path.join(movies, rs.STAGE_DIR, 'GAMES')
os.makedirs(stage)
open(os.path.join(stage, 't00.mkv'), 'w').write('movie')
with open(os.path.join(stage, 'job.json'), 'w') as f:
    json.dump({'label': 'GAMES', 'kind': 'Movie', 'files': [{'name': 't00.mkv', 'dur': 8000, 'id': 0}],
               'year': 1997, 'error': 'A folder for this movie already exists on the NAS: Games (1997)'}, f)
check('pick for a review disc', rs.set_pick(json.dumps({'target': 'GAMES', 'name': 'The Hunger Games', 'year': None})), '')
m = rs.read_job(stage)
check('review disc updated', (m['pick']['name'], m.get('year'), m.get('error')), ('The Hunger Games', None, None))
check('review disc queued again', stage in list(rs.SORT_Q.queue), True)
check('unknown work folder', bool(rs.set_pick(json.dumps({'target': 'nope', 'name': 'X'}))), True)

# The search the page uses
rs.jf_movie_search = lambda name, year=None, timeout=20: [dict(x, ImageUrl='https://image.tmdb.org/t/p/original/a.jpg',
                                                              ProviderIds={'Tmdb': '1'}) for x in hunger]
rs.jf_conf = lambda: {'token': 'x'}
r = rs.movie_search('the hunger games 2012')
check('search results', [(x['name'], x['year']) for x in r['results']][:2],
      [('The Hunger Games', 2012), ('The Hunger Games: Catching Fire', 2013)])
check('search thumbnail', r['results'][0]['poster'], 'https://image.tmdb.org/t/p/w185/a.jpg')
check('search marks films still in cinemas', [x['soon'] for x in r['results']], [False, False, True])

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

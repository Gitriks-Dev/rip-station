#!/usr/bin/env python3
"""A disc that holds several films (the Pokémon Movies 1-3 Collection Blu-ray) is ripped as one movie per film, each
filed under the film you pick for it, instead of as one 228-minute movie. Run: python3 tests/test_movie_set.py"""
import os, sys, json, tempfile

tmp = tempfile.mkdtemp(prefix='rs-set-')
movies = os.path.join(tmp, 'movies')
os.makedirs(movies)
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=movies, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

rs.own_like = lambda *a, **k: None
rs.add_event = lambda *a, **k: None
bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


def hms(s):
    h, m, sec = (int(x) for x in s.split(':'))
    return h * 3600 + m * 60 + sec


def title(tid, dur, chapters, segs):
    return {'id': tid, 'dur': hms(dur), 'chapters': chapters, 'segs': segs.split(','), 'bytes': 10e9, 'streams': []}


# What MakeMKV read from 'POKEMON MOVIES 1_3 COLLECTION' on Dec 20, 2026 (its disc log): #1 plays all three films
poke = {'name': 'Pokémon Movies 1-3 Collection', 'titles': [
    title(0, '1:13:24', 11, '1'), title(1, '3:47:49', 37, '12,0,1'), title(2, '1:20:00', 12, '0'),
    title(3, '1:14:24', 14, '12'), title(4, '0:02:12', 1, '5,7')]}
plan = rs.choose_titles(poke)
check('Pokémon 1-3: a movie disc', plan['type'], 'Movie')
check('Pokémon 1-3: the three films, in the order the disc plays them', [x['id'] for x in plan['titles']], [3, 2, 0])
check('Pokémon 1-3: marked as several films', plan.get('movies'), True)

# one film with two cuts that share their video is never split
cuts = {'name': 'Gladiator', 'titles': [title(0, '2:35:00', 30, '1,2,3'), title(1, '2:51:00', 32, '1,2,4,3'),
                                        title(2, '0:03:00', 1, '9')]}
check('two cuts of one film: still one movie', [x['id'] for x in rs.choose_titles(cuts)['titles']], [1])
check('two cuts: not several films', rs.movie_set(cuts), None)

# a film whose bonus features are inside the long title but add up to far less than it
bonus = {'name': 'Some Film', 'titles': [title(0, '2:10:00', 24, '1,2,3,4'), title(1, '0:50:00', 4, '2'),
                                         title(2, '0:12:00', 2, '3')]}
check('a 50-min piece of a film is not a second film', rs.movie_set(bonus), None)

# two films that overlap (share video) are not taken as a set
overlap = {'name': 'Double', 'titles': [title(0, '3:00:00', 30, '1,2,3'), title(1, '1:30:00', 15, '1,2'),
                                        title(2, '1:30:00', 15, '2,3')]}
check('films sharing video are not a set', rs.movie_set(overlap), None)

# a double feature with no extras
double = {'name': 'Double Feature', 'titles': [title(0, '3:05:00', 30, '7,8'), title(1, '1:35:00', 15, '7'),
                                               title(2, '1:30:00', 15, '8')]}
check('double feature', [x['id'] for x in rs.choose_titles(double)['titles']], [1, 2])

# 'POKEMON MOVIE 21' on Dec 20, 2026: MakeMKV calls it 'Pokemon Diamond and Pearl M10-11'; two films and no title
# that plays both. Only the 96-min one was ripped by 24.16.0.
dp = {'name': 'Pokemon Diamond and Pearl M10-11', 'titles': [
    title(0, '1:29:47', 12, '12'), title(1, '1:36:10', 12, '0'), title(2, '0:05:30', 1, '5,7')]}
plan = rs.choose_titles(dp)
check('M10-11: both films, in disc order', [x['id'] for x in plan['titles']], [0, 1])
check('M10-11: several films', plan.get('movies'), True)
# the same titles on a disc whose name says nothing: two cuts of one film kept apart, as before
check('no hint in the name: one movie', [x['id'] for x in rs.choose_titles(dict(dp, name='Some Film'))['titles']], [1])
for name, want in (('Pokemon Diamond and Pearl M10-11', 2), ('Pokémon Movies 1-3 Collection', 3), ('Pokemon Movie 21', None),
                   ('Double Feature', 0), ('Two-Movie Collection', 0), ('Rocky I-IV', None), ('Mission Impossible 2', None),
                   ('The Criterion Collection', None), ('Films 4 & 5', 2), ('Star Wars Episode 1', None)):
    check('films on label: ' + name, rs.films_on_label(name), want)
# the name says 2 but there are three long titles (a long documentary): the two longest
doc = {'name': 'Some Double Feature M1-2', 'titles': [title(0, '1:40:00', 20, '1'), title(1, '1:50:00', 20, '2'),
                                                       title(2, '0:50:00', 4, '3')]}
check('M1-2 with a long extra: the two films', [x['id'] for x in rs.choose_titles(doc)['titles']], [0, 1])

# 24.18.1: 'POKEMON BLACK AND WHITE DISC 1' (Black & White is a TV season) holds the two Victini films, 96 min each
hd = [{1: 'Video', 19: '1920x1080'}]
bw = {'name': 'POKEMON BLACK AND WHITE DISC 1', 'titles': [dict(title(0, '1:35:40', 16, '12'), streams=hd), dict(title(1, '1:36:02', 16, '0'), streams=hd),
                                                          dict(title(2, '0:02:00', 1, '5'), streams=hd)]}
plan = rs.choose_titles(bw)
check('a season-named Blu-ray with two films: movies', (plan['type'], plan.get('movies'), [x['id'] for x in plan['titles']]), ('Movie', True, [0, 1]))
sd = [{1: 'Video', 19: '720x480'}]
dvd = {'name': 'Pokemon Orange Islands Disc 2', 'titles': [dict(title(0, '1:27:00', 4, '1-3'), streams=sd), dict(title(1, '1:05:00', 3, '1-4'), streams=sd),
                                                          dict(title(2, '1:27:00', 4, '1-5'), streams=sd)]}
check('a DVD season disc of episode blocks is not films', rs.season_label_films(dvd), None)
eps = {'name': 'Some Show Season 1 Disc 1', 'titles': [dict(title(k, '0:44:00', 5, str(k)), streams=hd) for k in range(4)] + [dict(title(9, '1:10:00', 5, '9'), streams=hd)]}
check('a Blu-ray season disc with episodes is not films', rs.season_label_films(eps), None)

# Filing: every film needs a pick first; until then the disc waits in Needs review
stage = os.path.join(movies, rs.STAGE_DIR, 'Pokémon Movies 1-3 Collection')
os.makedirs(stage)
files = []
for n, tid in enumerate([3, 2, 0], 1):
    name = 'Pokémon Movies 1-3 Collection_t%02d.mkv' % tid
    open(os.path.join(stage, name), 'w').write('film %d' % n)
    files.append({'name': name, 'dur': [4464, 4800, 4404][n - 1], 'id': tid, 'film': n})
meta = {'label': 'Pokémon Movies 1-3 Collection', 'name': 'Pokémon Movies 1-3 Collection', 'kind': 'Movie',
        'files': files, 'films': {'1': {'name': 'Pokémon: The First Movie', 'year': 1998, 'tmdb': '10228'}}}
with open(os.path.join(stage, 'job.json'), 'w') as f:
    json.dump(meta, f)
job = {'baseBytes': 0, 'totalBytes': 5, 'doneBytes': 0, 'done': []}
try:
    rs.sort_disc(stage, meta, job)
    check('unpicked films hold the disc', 'filed', 'error')
except RuntimeError as e:
    check('unpicked films hold the disc', 'Pick movie 2, 3' in str(e), True)
check('nothing filed yet', sorted(x for x in os.listdir(movies) if x != rs.STAGE_DIR), [])

rs.refresh_lists()
row = [x for x in rs.C['review'] if x['label'] == meta['label']][0]
check('review row lists each film', [(f['n'], f['minutes'], f['pick']) for f in row['films']],
      [(1, 74, 'Pokémon: The First Movie'), (2, 80, None), (3, 73, None)])
check('review row has no single movie pick', row['movie'], False)

check('pick movie 2', rs.set_pick(json.dumps({'target': os.path.basename(stage), 'part': 2, 'name': 'Pokémon: The Movie 2000',
                                               'year': 1999, 'tmdb': '12599'})), '')
check('not filed until every film is picked', stage in list(rs.SORT_Q.queue), False)
check('a film number the disc does not have', bool(rs.set_pick(json.dumps({'target': os.path.basename(stage), 'part': 4, 'name': 'X'}))), True)
check('pick movie 3', rs.set_pick(json.dumps({'target': os.path.basename(stage), 'part': 3, 'name': 'Pokémon 3: The Movie',
                                               'year': 2000, 'tmdb': '10991'})), '')
check('filed once every film is picked', stage in list(rs.SORT_Q.queue), True)
check('picks remembered per film', (rs.saved_pick(rs.film_key(meta['label'], 3)) or {}).get('year'), 2000)

meta = rs.read_job(stage)
msg = rs.sort_disc(stage, meta, job)
check('three movies filed', msg, 'Added movies: Pokémon - The First Movie (1998), Pokémon - The Movie 2000 (1999), Pokémon 3 - The Movie (2000)')
for folder, leaf, text in (('Pokémon - The First Movie (1998) [tmdbid-10228]', 'Pokémon - The First Movie (1998).mkv', 'film 1'),
                           ('Pokémon - The Movie 2000 (1999) [tmdbid-12599]', 'Pokémon - The Movie 2000 (1999).mkv', 'film 2'),
                           ('Pokémon 3 - The Movie (2000) [tmdbid-10991]', 'Pokémon 3 - The Movie (2000).mkv', 'film 3')):
    p = os.path.join(movies, folder, leaf)
    check('filed: ' + leaf, os.path.isfile(p) and open(p).read(), text)

# the same film picked twice is refused before anything moves
stage2 = os.path.join(movies, rs.STAGE_DIR, 'TWICE')
os.makedirs(stage2)
for n in (1, 2):
    open(os.path.join(stage2, 't%d.mkv' % n), 'w').write('x')
meta2 = {'label': 'TWICE', 'kind': 'Movie', 'files': [{'name': 't1.mkv', 'dur': 5000, 'id': 1, 'film': 1},
                                                      {'name': 't2.mkv', 'dur': 5000, 'id': 2, 'film': 2}],
         'films': {'1': {'name': 'Same Film', 'year': 2001}, '2': {'name': 'Same Film', 'year': 2001}}}
try:
    rs.sort_disc(stage2, meta2, job)
    check('same film twice refused', 'filed', 'error')
except RuntimeError as e:
    check('same film twice refused', 'same film' in str(e), True)
check('nothing moved', sorted(os.listdir(stage2)), ['t1.mkv', 't2.mkv'])

# Picking while the disc rips
rs.S['phase'] = 'ripping'
rs.S['disc'] = {'name': 'Pokémon Movies 1-3 Collection', 'label': 'POKE', 'kind': 'Movie',
                'titles': [{'label': 'Movie 1'}, {'label': 'Movie 2'}],
                'films': [{'n': 1, 'minutes': 74, 'pick': None}, {'n': 2, 'minutes': 80, 'pick': None}]}
check('pick film 2 on the disc', rs.set_pick(json.dumps({'target': 'disc', 'part': 2, 'name': 'Pokémon: The Movie 2000', 'year': 1999})), '')
check('film 2 picked', rs.S['disc']['films'][1]['pick']['name'], 'Pokémon - The Movie 2000')
check('its row shows the film', rs.S['disc']['titles'][1]['label'], 'Pokémon - The Movie 2000 (1999)')
check('no single pick for the disc', 'pick' in rs.S['disc'], False)
check('remembered for this disc', (rs.saved_pick(rs.film_key('POKE', 2)) or {}).get('year'), 1999)
check('a film the disc does not have', bool(rs.set_pick(json.dumps({'target': 'disc', 'part': 3, 'name': 'X'}))), True)

# Disc logs: filing renames the log while the ripping side still writes to it; both follow the new name
rs.DISC_LOGS = os.path.join(tmp, 'discs')
os.makedirs(rs.DISC_LOGS)
lid = rs.job_log_start('rip', 'POKEMON MOVIES 1_3 COLLECTION')
rs.job_log_use('copy', lid, 'x')
rs.job_log_rename('copy', 'Pokémon - The First Movie (1998)')
rs.job_log_write('Disc done', 'rip')
logs = sorted(os.listdir(rs.DISC_LOGS))
check('one log for the disc', len(logs), 1)
check('its last line is in it', 'Disc done' in open(os.path.join(rs.DISC_LOGS, logs[0]), encoding='utf-8').read(), True)

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

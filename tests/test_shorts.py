#!/usr/bin/env python3
"""Tom and Jerry: The Golden Era Anthology (six Blu-rays of 6-10 minute cartoon shorts, then extras): each short is
ripped on its own and filed as an episode of 'Tom and Jerry', one season per year, with an .nfo holding its name.
Run: python3 tests/test_shorts.py"""
import os, sys, json, tempfile

tmp = tempfile.mkdtemp(prefix='rs-shorts-')
tv, movies = os.path.join(tmp, 'tv'), os.path.join(tmp, 'movies')
os.makedirs(tv)
os.makedirs(movies)
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=movies, RS_TV=tv, RS_HOME=tmp)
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


def title(tid, secs, chapters, segs):
    return {'id': tid, 'dur': secs, 'chapters': chapters, 'segs': segs.split(','), 'bytes': 1e9, 'streams': []}


shorts_all = rs.shorts_list()
check('114 shorts in the list', len(shorts_all), 114)
check('the first one', shorts_all[0], (1940, 1, 'Puss Gets the Boot'))
check('the last one', shorts_all[-1], (1958, 5, 'Tot Watchers'))
check('numbered within each year', shorts_all[28], (1947, 3, 'The Cat Concerto'))

# Disc 1: 23 shorts, a play all (#0) that plays them in an order other than the title numbers, a second copy of
# short 5 with the same clips, and a 3-min trailer
clips = ['%05d' % (800 + k) for k in range(23)]
order = clips[:]
order[0], order[1] = order[1], order[0]                       # the play all starts with clip 00801
d1 = {'name': 'Tom and Jerry Golden Era Anthology Disc 1', 'titles':
      [title(0, 23 * 450, 23, ','.join(order))] + [title(k + 1, 420 + k * 5, 3, c) for k, c in enumerate(clips)]
      + [title(30, 445, 3, clips[4]), title(31, 180, 1, '00900')]}
plan = rs.choose_titles(d1)
check('disc 1: a Tom and Jerry disc of shorts', (plan['type'], plan.get('shorts')), ('TV show', 'shorts'))
check('disc 1: 23 shorts, the copy and the trailer left out', len(plan['titles']), 23)
check('disc 1: in the order the play all plays them', [x['id'] for x in plan['titles']][:4], [2, 1, 3, 4])

# a short left out of the play all is another version of one: not ripped
d1b = dict(d1, titles=d1['titles'] + [title(40, 430, 3, '00950')])
check('a short the play all leaves out is skipped', 40 in [x['id'] for x in rs.choose_titles(d1b)['titles']], False)

# no play all: by title number
d1c = dict(d1, titles=[x for x in d1['titles'] if x['id'] != 0])
check('no play all: by title number', [x['id'] for x in rs.choose_titles(d1c)['titles']][:3], [1, 2, 3])

# the extras disc: featurettes, a pencil test, three CinemaScope shorts and a play all of the shorts
d6 = {'name': 'Tom and Jerry Golden Era Anthology Disc 6', 'titles': [
    title(0, 1500, 5, '00001'), title(1, 1320, 5, '00002'), title(2, 150, 1, '00003'),
    title(3, 480, 2, '00004'), title(4, 400, 2, '00005'), title(5, 420, 2, '00006'),
    title(6, 1300, 6, '00004,00005,00006')]}
plan6 = rs.choose_titles(d6)
check('disc 6: the extras', (plan6['type'], plan6.get('shorts')), ('TV show', 'specials'))
check('disc 6: every extra, not the play all', [x['id'] for x in plan6['titles']], [0, 1, 2, 3, 4, 5])

# The real disc 1 (Dec 21, 2026): #0 is a 5:40 silent clip with 34 chapters (video only), #1-#22 are the shorts
V = {1: 'Video', 5: 'V_MPEG4/ISO/AVC'}
A = {1: 'Audio', 2: 'Stereo', 3: 'eng', 6: 'DTS-HD MA'}
real = [dict(title(0, 340, 34, '01072'), streams=[V])] + \
       [dict(title(k, 420 + k, 0, '%05d' % (1200 + k)), streams=[V, A]) for k in range(1, 23)]
pr = rs.choose_titles({'name': 'Tom and Jerry: The Golden Era Anthology 1940-1958 Disc 1', 'titles': real})
check('disc 1: the silent clip is not a short', [x['id'] for x in pr['titles']], list(range(1, 23)))
check('a title with no streams listed still counts', rs.silent(title(1, 420, 0, '1')), False)
d6s = dict(d6, titles=d6['titles'] + [dict(title(9, 300, 20, '00099'), streams=[V])])
check('disc 6: a silent clip is not an extra', 9 in [x['id'] for x in rs.choose_titles(d6s)['titles']], False)

# The real disc 6 (Dec 21, 2026): the silent clip, six long extras and eight extras as short as a cartoon
real6 = [dict(title(0, 340, 34, '01072'), streams=[V])] + [dict(title(k, d, 0, '%05d' % (1213 + k)), streams=[V, A])
         for k, d in enumerate([1858, 1899, 1661, 541, 1029, 435, 470, 1632, 1367, 330, 548, 510, 399, 390], 1)]
p6 = rs.choose_titles({'name': 'Tom and Jerry: The Golden Era Anthology 1940-1958 Disc 6', 'titles': real6})
check('disc 6: the extras, all 14 of them', (p6.get('shorts'), [x['id'] for x in p6['titles']]), ('specials', list(range(1, 15))))
check('disc 6 by its label', rs.extras_disc('TJ_GOLDEN_ERA_ANTHOLOGY_D6'), True)
check('disc 5 by its label is not', rs.extras_disc('TJ_GOLDEN_ERA_ANTHOLOGY_D5'), False)
p1 = rs.choose_titles({'name': 'Tom and Jerry: The Golden Era Anthology 1940-1958 Disc 1', 'titles': real})
check('disc 1 is still a disc of shorts', p1.get('shorts'), 'shorts')

check('a label without the name', rs.is_shorts_disc_name('GOLDEN_ERA_ANTHOLOGY_D2'), True)
# other discs are not touched
check('a Tom and Jerry movie is not a shorts disc', rs.shorts_plan({'name': 'Tom and Jerry The Movie', 'titles': d1['titles']}), None)
check('another cartoon disc is not', rs.shorts_plan({'name': 'Looney Tunes Platinum', 'titles': d1['titles']}), None)


# Filing disc 1, then disc 2
def stage_disc(label, n, shorts='shorts'):
    stage = os.path.join(tv, rs.STAGE_DIR, label)
    os.makedirs(stage, exist_ok=True)
    files = []
    for k in range(n):
        name = '%s_t%02d.mkv' % (label, k)
        open(os.path.join(stage, name), 'w').write('%s %d' % (label, k))
        files.append({'name': name, 'dur': 420, 'id': k})
    meta = {'label': label, 'name': label, 'kind': 'TV show', 'files': files, 'shorts': shorts}
    return stage, meta


job = {'baseBytes': 0, 'totalBytes': 5, 'doneBytes': 0, 'done': []}
check('nothing filed yet: start at short 1', rs.shorts_names('shorts', 2), shorts_all[:2])
stage, meta = stage_disc('TJ D1', 23)
msg = rs.sort_disc(stage, meta, job)
check('disc 1 filed', msg, "Tom and Jerry: added shorts 1-23 of 114, Puss Gets the Boot (1940) to Springtime for Thomas (1946)")
show = os.path.join(tv, 'Tom and Jerry (1940)')
first = os.path.join(show, 'Season 1940', 'Tom and Jerry - S1940E01 - Puss Gets the Boot.mkv')
check('short 1 in Season 1940', os.path.isfile(first) and open(first).read(), 'TJ D1 0')
nfo = open(first[:-4] + '.nfo', encoding='utf-8').read()
check('its .nfo has the name, season and episode', all(x in nfo for x in ('<title>Puss Gets the Boot</title>', '<season>1940</season>',
                                                                       '<episode>1</episode>', '<lockdata>true</lockdata>')), True)
tvshow = open(os.path.join(show, 'tvshow.nfo'), encoding='utf-8').read()
check('the show is "Tom and Jerry" from 1940, not looked up online', ('<title>Tom and Jerry</title>' in tvshow, '<lockdata>true</lockdata>' in tvshow), (True, True))
check('a name with an apostrophe and !', os.path.isfile(os.path.join(show, 'Season 1943', "Tom and Jerry - S1943E01 - Sufferin' Cats!.mkv")), True)
check('next disc starts at short 24', rs.shorts_filed(), 23)
check('the page names the next disc', rs.shorts_names('shorts', 1), [(1946, 2, 'The Milky Waif')])

stage, meta = stage_disc('TJ D2', 23)
msg = rs.sort_disc(stage, meta, job)
check('disc 2 carries on', msg, "Tom and Jerry: added shorts 24-46 of 114, The Milky Waif (1946) to Tennis Chumps (1949)")
check('an accented name', rs.shorts_list()[88][2], 'Touché, Pussy Cat!')

# too many shorts for what is left
stage, meta = stage_disc('TJ D9', 80)
try:
    rs.sort_disc(stage, meta, job)
    check('more shorts than are left is refused', 'filed', 'error')
except RuntimeError as e:
    check('more shorts than are left is refused', 'ripped in order' in str(e), True)

# the extras disc
stage, meta = stage_disc('TJ D6', 3, 'specials')
check('extras disc filed', rs.sort_disc(stage, meta, job), 'Tom and Jerry: added 3 special features')
sp = os.path.join(show, 'Season 00', 'Tom and Jerry - S00E01 - Special Feature 1.mkv')
check('extras in Season 00 (Specials)', os.path.isfile(sp), True)
check('more extras carry on the numbering', rs.shorts_names('specials', 1), [(0, 4, 'Special Feature 4')])

# the Library's TV tab lists the show with a season per year
rs.jf_season_posters = lambda: {}
rs.jf_season_formats = lambda: {}
lib = rs.tv_library(force=True)
tj = [s for s in lib['shows'] if s['name'] == 'Tom and Jerry'][0]
check('Library: Tom and Jerry seasons', [x['season'] for x in tj['seasons']][:3], [0, 1940, 1941])

print('\nall passed' if not bad else '\n%d failed' % bad)
sys.exit(1 if bad else 0)

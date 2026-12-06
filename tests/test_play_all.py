#!/usr/bin/env python3
"""A movie disc with a pile of extras must not be taken for a TV show. The Hunger Games: Catching Fire 4K has a
146-min film and 136 min of 1080p extras in 8 parts; the film was taken for their 'Play All', so the disc was ripped
as TV episodes. Run: python3 tests/test_play_all.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-pa-')
os.environ.update(RS_DATA=tmp, RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

rs.add_event = lambda *a, **k: None
bad = 0


def check(label, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', label, got, '' if ok else ', want %r' % (want,)))


def vid(h):
    return {1: 'Video', 5: 'V_MPEGH/ISO/HEVC' if h == 2160 else 'V_MPEG4/ISO/AVC', 19: '%dx%d' % (h * 16 // 9, h)}


AUD = {1: 'Audio', 4: 'English', 5: 'A_AC3', 7: 'Dolby Digital', 14: '2'}


def title(tid, mins, h, segs, chapters=4):
    return {'id': tid, 'dur': mins * 60, 'bytes': 1e9, 'chapters': chapters, 'segs': segs, 'streams': [vid(h), AUD]}


extras = [(5, 11), (4, 13), (8, 18), (3, 17), (2, 15), (1, 20), (0, 15), (11, 28)]   # minutes, as on the real disc
for with_segs in (True, False):
    t = [title(tid, m, 1080, ['%05d' % (100 + tid)] if with_segs else []) for tid, m in extras]
    # the real disc's film title lists the extras' clips among its own (the extras still got picked up through it)
    t.append(title(9, 146, 2160, (['00001'] + [x for e in t for x in e['segs']]) if with_segs else [], chapters=24))
    plan = rs.choose_titles({'name': 'The Hunger Games: Catching Fire', 'titles': t})
    check('Catching Fire 4K is a movie (%s segment info)' % ('with' if with_segs else 'without'),
          (plan['type'], [x['id'] for x in plan['titles']]), ('Movie', [9]))

# a real TV disc: 1080p episodes and a Play All built from them stays a TV show
eps = [title(i, 22, 1080, ['%05d' % i]) for i in range(1, 7)]
pa = title(20, 132, 1080, ['%05d' % i for i in range(1, 7)], chapters=30)
plan = rs.choose_titles({'name': 'Avatar The Last Airbender Book 1 Disc 1', 'titles': eps + [pa]})
check('TV disc with a real Play All', (plan['type'], len(plan['titles'])), ('TV show', 6))
# same TV disc when MakeMKV gives no segment info: the picture sizes match, so still a TV show
eps2 = [dict(e, segs=[]) for e in eps]
plan = rs.choose_titles({'name': 'Some Show Disc 1', 'titles': eps2 + [dict(pa, segs=[])]})
check('TV disc without segment info', (plan['type'], len(plan['titles'])), ('TV show', 6))

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

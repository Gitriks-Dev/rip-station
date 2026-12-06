#!/usr/bin/env python3
"""Which version of a movie gets ripped when a disc has two cuts: the one with the best sound, and the longest
one when the sound is the same. Run: python3 tests/test_pick.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-pick-')
os.environ.update(RS_DATA=tmp, RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

events = []
rs.add_event = lambda lvl, msg, src='rip': events.append(msg)
bad = 0


def check(label, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', label, got, '' if ok else ', want %r' % (want,)))


VIDEO = {1: 'Video', 5: 'V_MPEGH/ISO/HEVC', 7: 'MpegH HEVC Main10@L5.1', 19: '3840x2160', 21: '23.976 (24000/1001)'}


def audio(codec, ch='6', lang='English', text=''):
    return {1: 'Audio', 4: lang, 5: codec, 7: text or codec, 14: ch}


def title(tid, secs, *tracks, chapters=20):
    return {'id': tid, 'dur': secs, 'bytes': 50e9, 'chapters': chapters, 'segs': [], 'streams': [VIDEO] + list(tracks)}


# Fast & Furious 6 4K: theatrical 2:10:06 with DTS:X, extended 2:11:02 with DTS 5.1 only
ff6 = {'name': 'Fast and Furious 6', 'titles': [
    title(0, 7806, audio('A_DTS', '8', text='DTS-HD MA DTS:X'), audio('A_DTS', lang='Spanish', text='DTS')),
    title(1, 7862, audio('A_DTS', text='DTS'), audio('A_DTS', lang='Spanish', text='DTS'))]}
plan = rs.choose_titles(ff6)
check('better sound wins over a slightly longer cut', [x['id'] for x in plan['titles']], [0])
check('the choice is explained', any('better sound' in e and 'DTS:X' in e for e in events), True)

# same sound on both cuts: the longest one, as before
events.clear()
same = {'name': 'Gladiator', 'titles': [title(0, 9300, audio('A_TRUEHD', '8', text='TrueHD Atmos')),
                                        title(1, 10260, audio('A_TRUEHD', '8', text='TrueHD Atmos'))]}
check('equal sound: longest cut', [x['id'] for x in rs.choose_titles(same)['titles']], [1])
check('nothing to explain', events, [])

# a much shorter title with better sound (a bonus feature) is not a cut of the movie
doc = {'name': 'Old Movie', 'titles': [title(0, 7200, audio('A_AC3', text='Dolby Digital')),
                                       title(1, 3700, audio('A_LPCM', '2', text='LPCM'))]}
check('bonus feature not picked', [x['id'] for x in rs.choose_titles(doc)['titles']], [0])

# a commentary track does not count as the movie's sound
comm = {'name': 'Movie', 'titles': [title(0, 7000, audio('A_DTS', text='DTS')),
                                    title(1, 7100, audio('A_AC3', text='Dolby Digital'), {**audio('A_TRUEHD', text='TrueHD'), 4: 'English (commentary)'})]}
check('sound ranks', (rs.sound_rank('DTS:X 7.1 · English'), rs.sound_rank('DTS-HD MA 5.1'), rs.sound_rank('DTS 5.1 · English'),
                      rs.sound_rank('Dolby TrueHD Atmos 7.1'), rs.sound_rank('Dolby Digital Plus 7.1')), (9, 8, 4, 9, 5))
check('commentary ignored', [x['id'] for x in rs.choose_titles(comm)['titles']], [0])

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

#!/usr/bin/env python3
"""The library's sound badges: only Dolby TrueHD Atmos, DTS:X and DTS-HD Master Audio, read from Jellyfin's
audio tracks. Run: python3 tests/test_sound.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-sound-')
os.environ.update(RS_DATA=tmp, RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402


def a(codec, profile='', title='', ch=6, disp=''):
    return {'Type': 'Audio', 'Codec': codec, 'Profile': profile, 'Title': title, 'Channels': ch, 'DisplayTitle': disp}


cases = [
    ('Atmos + DTS:X + DD', [a('truehd', 'Dolby TrueHD + Dolby Atmos', ch=8), a('dts', 'DTS:X', ch=8), a('ac3', ch=6), a('ac3', ch=2)],
     [{'f': 'atmos', 'ch': '7.1'}, {'f': 'dtsx', 'ch': '7.1'}]),
    ('DTS-HD MA only', [a('dts', 'DTS-HD MA', ch=6), a('ac3', ch=6)], [{'f': 'dtshd', 'ch': '5.1'}]),
    ('DTS:X beats DTS-HD MA', [a('dts', 'DTS-HD MA', ch=8), a('dts', disp='English - DTS:X - 7.1', ch=8)], [{'f': 'dtsx', 'ch': '7.1'}]),
    ('plain TrueHD, DD+ Atmos, DTS', [a('truehd', 'Dolby TrueHD', ch=8), a('eac3', 'Dolby Digital Plus + Dolby Atmos'), a('dts', 'DTS')], []),
    ('commentary skipped', [a('dts', 'DTS-HD MA', title='Director Commentary', ch=2)], []),
    ('video stream ignored', [{'Type': 'Video', 'Codec': 'hevc'}], []),
    ('nothing', None, []),
]
bad = 0
for name, streams, want in cases:
    got = rs.best_sound(streams)
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', name, got, '' if ok else ', want %r' % want))
print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

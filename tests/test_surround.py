#!/usr/bin/env python3
"""A movie plays its surround sound first, not the stereo track a DVD lists first (Face/Off, Dec 18, 2026).
Run: python3 tests/test_surround.py (the file test needs ffmpeg and mkvtoolnix; it is skipped without them)"""
import os, sys, json, shutil, subprocess, tempfile

tmp = tempfile.mkdtemp(prefix='rs-surround-')
movies = os.path.join(tmp, 'movies')
os.makedirs(movies)
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=movies, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


def a(ch, lang='eng', default=False, name='', codec='AC-3'):
    return {'type': 'audio', 'codec': codec, 'properties': {'audio_channels': ch, 'language': lang,
                                                            'default_track': default, 'track_name': name}}


v = {'type': 'video', 'properties': {}}
# Face/Off's DVD: English stereo (default), English 5.1, French stereo
check('Face/Off: 5.1 takes over', rs.surround_fix({'tracks': [v, a(2, default=True), a(6), a(2, 'fre')]}), 2)
check('5.1 already default', rs.surround_fix({'tracks': [v, a(6, default=True), a(2)]}), None)
check('only stereo', rs.surround_fix({'tracks': [v, a(2, default=True), a(2, 'fre')]}), None)
check('surround in another language only', rs.surround_fix({'tracks': [v, a(2, default=True), a(6, 'fre')]}), None)
check('commentary in 5.1 is not picked', rs.surround_fix({'tracks': [v, a(2, default=True), a(6, name='Commentary')]}), None)
check('no default flag: first counts', rs.surround_fix({'tracks': [v, a(2), a(6)]}), 2)
check('same speakers, better codec is left alone', rs.surround_fix({'tracks': [v, a(6, default=True), a(6, codec='DTS')]}), None)
check('best of two surround tracks', rs.surround_fix({'tracks': [v, a(2, default=True), a(6), a(8, codec='TrueHD Atmos')]}), 3)
check('one track', rs.surround_fix({'tracks': [v, a(2, default=True)]}), None)

if shutil.which('ffmpeg') and shutil.which('mkvpropedit'):
    d = os.path.join(movies, 'Face Off (1997) [tmdbid-754]')
    os.makedirs(d)
    f = os.path.join(d, 'Face Off (1997).mkv')
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=black:s=64x48:d=1',
                    '-f', 'lavfi', '-i', 'anullsrc=cl=stereo:r=48000', '-f', 'lavfi', '-i', 'anullsrc=cl=5.1:r=48000',
                    '-f', 'lavfi', '-i', 'anullsrc=cl=stereo:r=48000', '-map', '0', '-map', '1', '-map', '2', '-map', '3',
                    '-t', '1', '-c:v', 'mpeg2video', '-c:a', 'ac3',
                    '-metadata:s:a:0', 'language=eng', '-metadata:s:a:0', 'title=Stereo',
                    '-metadata:s:a:1', 'language=eng', '-metadata:s:a:1', 'title=Surround 5.1',
                    '-metadata:s:a:2', 'language=fre', '-disposition:a:0', 'default',
                    '-disposition:a:1', '0', '-disposition:a:2', '0', f], check=True)
    rs.jf_refresh = lambda: None
    rs.surround_sweep()
    flags = [t['properties'].get('default_track') for t in rs.mkv_json(f)['tracks'] if t['type'] == 'audio']
    check('sweep made 5.1 the default', flags, [False, True, False])
    check('sweep runs once', os.path.exists(os.path.join(rs.DATA, 'surround-sweep-done')), True)
    check('a fixed file is left alone', rs.default_to_surround(f), False)
else:
    print('skip file test (needs ffmpeg and mkvtoolnix)')

shutil.rmtree(tmp, ignore_errors=True)
print('all passed' if not bad else '%d FAILED' % bad)
sys.exit(1 if bad else 0)

#!/usr/bin/env python3
"""MakeMKV gets internet access (for fresh 4K key data) for every disc; with a longer interval set, only when it is due
or on the second try at a disc that wouldn't open. Run: python3 tests/test_makemkv_online.py"""
import os, sys, tempfile, time

tmp = tempfile.mkdtemp(prefix='rs-mk-')
os.environ.update(RS_DATA=tmp, RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp, RS_MAKEMKV_KEY='T-test')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

rs.add_event = lambda *a, **k: None
rs.MK_KEY = 'T-test'
conf = os.path.join(rs.HOME, '.MakeMKV', 'settings.conf')
bad = 0


def online():
    return [l for l in rs.read_lines(conf) if l.startswith('app_UpdateEnable')]


def check(label, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', label, got, '' if ok else ', want %r' % (want,)))


open(rs.MK_READY, 'w').write('x')                       # a disc has been read before
rs.ensure_key()
check('every disc: online', online(), ['app_UpdateEnable = "1"'])
rs.MK_ONLINE_EVERY = 24 * 3600                          # the rest checks the once-a-day mode
rs.ensure_key()
check('after a start-up with no disc yet: still online', online(), ['app_UpdateEnable = "1"'])
rs.ensure_key()
check('first disc of the day: online', online(), ['app_UpdateEnable = "1"'])
fake = os.path.join(tmp, 'fake-makemkvcon')
with open(fake, 'w') as f:
    f.write('#!/bin/sh\necho \'MSG:1011,0,1,"Using LibreDrive mode (v06.3 id=X)","x"\'\n')
os.chmod(fake, 0o755)
rs.MAKEMKV = fake
rs.run_makemkv(['info', 'dev:/dev/sr0'])
check('a disc read online marks the day done', os.path.exists(rs.MK_ONLINE_LAST), True)
rs.ensure_key()
check('next disc the same day: offline', online(), ['app_UpdateEnable = "0"'])
rs.ensure_key(online=True)
check('second try at a disc that would not open: online', online(), ['app_UpdateEnable = "1"'])
rs.ensure_key()
check('then offline again', online(), ['app_UpdateEnable = "0"'])
old = time.time() - 25 * 3600
os.utime(rs.MK_ONLINE_LAST, (old, old))
rs.ensure_key()
check('a day later: online', online(), ['app_UpdateEnable = "1"'])
check('key kept', [l for l in rs.read_lines(conf) if l.startswith('app_Key')], ['app_Key = "T-test"'])

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

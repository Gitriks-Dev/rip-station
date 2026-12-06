#!/usr/bin/env python3
"""22.0.2: a retry started while the drive is still recovering ('Failed to open disc') is not counted as a try.
Run: python3 tests/test_retry.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-retry-')
os.environ.update(RS_DATA=tmp, RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

bad = 0


def check(label, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', label, got, '' if ok else ', want %r' % (want,)))


sith_try2 = ['MSG:1005,0,1,"MakeMKV v2.0.0 linux(x64-release) started","%1 started","MakeMKV v2.0.0 linux(x64-release)"]',
             'MSG:2003,0,0,"Scanning CD-ROM devices","x"', 'MSG:5010,0,0,"Failed to open disc","Failed to open disc"']
check('drive not ready spotted', rs.could_not_open(sith_try2), True)
real_fail = ['MSG:5003,0,2,"Failed to save title 0 to file x.mkv","x"', 'MSG:5037,0,2,"Copy complete. 0 titles saved, 1 failed.","x"']
check('real read failure is a real try', rs.could_not_open(real_fail), False)
os.environ['RS_FAKE_DISC'] = ''
rs.FAKE_DISC = os.path.join(tmp, 'label')
check('fake drive is always ready', rs.drive_ready(timeout=1, settle=0), True)

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

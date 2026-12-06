#!/usr/bin/env python3
"""A rip cut off by a restart leaves a half-written MKV; it must be cleared before the next try (MakeMKV would ask
to overwrite it and wait forever). Finished titles stay. Run: python3 tests/test_partials.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-part-')
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

stage = os.path.join(tmp, 'stage')
os.makedirs(stage)
for name, data in (('The Hunger Games-FPL_MainFeature_t11.mkv', 'half'), ('Show_t01.mkv', 'done!'), ('Show_t02.mkv', 'half'), ('job.json', '{}')):
    open(os.path.join(stage, name), 'w').write(data)
rs.append_line(rs.DONE_TITLES, 'Show_t01.mkv|5')
gone = rs.clear_partials(stage)
left = sorted(os.listdir(stage))
bad = 0
for what, got, want in (('removed', gone, ['Show_t02.mkv', 'The Hunger Games-FPL_MainFeature_t11.mkv']),
                        ('kept', left, ['Show_t01.mkv', 'job.json'])):
    ok = got == want
    bad += not ok
    print('%s %s -> %r' % ('ok  ' if ok else 'FAIL', what, got))
print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

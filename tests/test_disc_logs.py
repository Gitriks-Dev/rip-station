#!/usr/bin/env python3
"""One log per disc: rip and filing events land in the disc's own file, the file is renamed after the movie when
it is filed, history rows point at it, and only real log ids can be opened.
Run: python3 tests/test_disc_logs.py"""
import os, sys, tempfile, threading

tmp = tempfile.mkdtemp(prefix='rs-logs-')
os.environ.update(RS_DATA=tmp, RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

bad = 0


def check(label, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', label, got, '' if ok else ', want %r' % (want,)))


# the rip side
lid = rs.job_log_start('rip', 'GLADIATOR_2000')
rs.add_event('info', 'Reading the disc')
rs.job_log_write('[MKV  ] Saving 1 titles into directory')
rs.add_history('rip', 'GLADIATOR_2000', 'Ripped 1 title(s) in 30:00')
path = rs.job_log_path(lid)
check('log made under data/logs/discs', os.path.dirname(path), rs.DISC_LOGS)
check('named after the disc', os.path.basename(path), lid + ' GLADIATOR_2000.log')
text = open(path, encoding='utf-8').read()
check('rip event in the disc log', 'Reading the disc' in text, True)
check('MakeMKV message in the disc log', 'Saving 1 titles' in text, True)
check('history row points at the log', rs.read_history()[-1].get('log'), lid)
rs.job_log_end('rip')
rs.add_event('info', 'Waiting for a disc')
check('nothing written once the disc is done', 'Waiting for a disc' in open(path, encoding='utf-8').read(), False)

# the filing side, on another thread, carries on in the same file and renames it
def filing():
    rs.job_log_use('copy', lid, 'GLADIATOR_2000')
    rs.add_event('info', 'Filing it', 'copy')
    rs.add_event('info', 'Rip event while filing', 'rip')       # belongs to no disc right now: not in this log
    rs.job_log_rename('copy', rs.filed_name('Added movie: Gladiator (2000)'))
    rs.add_history('copy', 'GLADIATOR_2000', 'Added movie: Gladiator (2000) (81.2 GB in 4:00)')
    rs.job_log_end('copy')
th = threading.Thread(target=filing)
th.start(); th.join()
path2 = rs.job_log_path(lid)
check('renamed after the movie', os.path.basename(path2), lid + ' Gladiator (2000).log')
text = open(path2, encoding='utf-8').read()
check('filing event in the same log', 'Filing it' in text and 'Reading the disc' in text, True)
check('other events stay out', 'Rip event while filing' in text, False)
check('filed history row points at the same log', rs.read_history()[-1].get('log'), lid)
check('listed', [(x['id'], x['name']) for x in rs.disc_logs()], [(lid, 'Gladiator (2000)')])

# names
check('TV name', rs.filed_name('Legend of Korra season 2: added episodes 1-7'), 'Legend of Korra season 2')
check('music name', rs.filed_name('Added to Music: Queen - Greatest Hits (17 tracks)'), 'Queen - Greatest Hits')
check('videos name', rs.filed_name('Added to Videos: Disc 26 - Summer (4 clips)'), 'Disc 26 - Summer')
check('unknown message', rs.filed_name('something else'), '')
check('unsafe characters', rs.log_file_name('A/B: C?'), 'A-B- C-')

# only real ids open a file
check('path tricks refused', rs.job_log_path('../../settings'), None)
check('glob tricks refused', rs.job_log_path('*'), None)
check('unknown id', rs.job_log_path('2001-01-01 00.00.00'), None)

# an old job without a log gets a fresh one when filed
new = rs.job_log_use('copy', None, 'Old Disc')
check('fresh log for an old job', os.path.basename(rs.job_log_path(new)), new + ' Old Disc.log')
rs.job_log_end('copy')

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

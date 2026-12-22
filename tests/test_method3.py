#!/usr/bin/env python3
"""Method 3 (Tom and Jerry box set, Dec 2026): MakeMKV saves every title of the disc in one run instead of reading the
disc again before each title. Titles that come out whole count as ripped; any other title is ripped again on its own
with Method 1. Picking it on the page while the first title rips switches straight to it, and it stays on for the
next discs. Run: python3 tests/test_method3.py"""
import os, sys, json, tempfile

tmp = tempfile.mkdtemp(prefix='rs-method3-')
for d in ('data', 'movies', 'tv', 'home'):
    os.makedirs(os.path.join(tmp, d))
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=os.path.join(tmp, 'movies'), RS_TV=os.path.join(tmp, 'tv'),
                  RS_HOME=os.path.join(tmp, 'home'), RS_DRIVE=os.path.join(tmp, 'drive'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

rs.own_like = lambda *a, **k: None
events = []
rs.add_event = lambda lvl, msg, *a, **k: events.append(msg)
bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


NAME = 'THREE FILMS'
disc = {'name': NAME, 'titles': [
    {'id': n, 'dur': 5700 + 60 * n, 'chapters': 20, 'segs': [str(n)], 'bytes': 1000, 'streams': [], 'file': '%s_t%02d.mkv' % (NAME, n)}
    for n in range(3)]}
log = []
plan = {'bad': set(), 'switch_in_m1': None}
DURS = {t['file']: t['dur'] for t in disc['titles']}


def fake(args, on_progress=None, minlen=None):
    if args[0] != 'mkv':
        return [], 0, 1
    out = args[-1]
    if args[2] == 'all':
        log.append('all')
        assert os.path.basename(out) == rs.M3_DIR, out
        msgs = []
        for t in disc['titles']:
            whole = t['id'] not in plan['bad']
            open(os.path.join(out, t['file']), 'wb').write(b'x' * (1000 if whole else 300))
            if on_progress:
                on_progress(0.5, 0.5, 1)
            if not whole:
                msgs.append('MSG:5003,0,2,"Failed to save title %d to file %s","x"' % (t['id'], t['file']))
        n = len(disc['titles']) - len(plan['bad'])
        return msgs + ['MSG:5036,0,1,"Copy complete. %d titles saved, %d failed."' % (n, len(plan['bad']))], 0, 1
    log.append('m1 #' + args[2])
    f = os.path.join(out, '%s_t%02d.mkv' % (NAME, int(args[2])))
    open(f, 'wb').write(b'x' * 10)
    if plan['switch_in_m1']:
        rs.S['phase'] = 'ripping'
        check('the switch answers', rs.handle_cmd('method', plan['switch_in_m1']), None)
        plan['switch_in_m1'] = None
        return ['MSG:2003,0,0,"killed"'], -9, 1
    open(f, 'wb').write(b'x' * 1000)
    return ['MSG:5036,0,1,"Copy complete. 1 titles saved."'], 0, 1


rs.run_makemkv = fake
rs.shutil.which = (lambda real: lambda n, *a, **k: '/usr/bin/ffprobe' if n == 'ffprobe' else real(n, *a, **k))(rs.shutil.which)   # also where it isn't installed
rs.chapter_starts = lambda p, timeout=120: ([], DURS.get(os.path.basename(p), 0) if os.path.getsize(p) >= 1000 else 12.0)
killed = []
rs.kill_makemkv = lambda: killed.append(1)
for n in ('set_read_speed', 'eject', 'notify', 'ensure_key', 'start_probe', 'apply_probe', 'drive_ready', 'umount_disc', 'mark_careful'):
    setattr(rs, n, lambda *a, **k: None)
rs.CAREFUL_SPEEDS = []
rs.get_poster = lambda *a, **k: None
rs.disc_name = lambda name, vol: name
rs.parse_info = lambda lines: json.loads(json.dumps(disc))


def rip(vol):
    del log[:], events[:]
    rs.S.update(volume=NAME, phase='disc')
    rs.set_disc_kind(json.dumps({'kind': 'movies'}))
    rs.rip_disc(NAME + '|' + vol)
    return rs.S['disc']


# 1. Method 3 is on (picked on an earlier disc): one run for the whole disc; title #1 didn't come out whole, so it is
#    ripped again on its own with Method 1
s = rs.get_settings(); s['method3'] = True; rs.save_settings(s)
plan['bad'] = {1}
d = rip('1')
check('one run for the disc, then only the bad title again with Method 1', log, ['all', 'm1 #1'])
check('all three made', [r['status'] for r in d['titles']], ['done', 'done', 'done'])
check('the page shows which method made each', [r['note'] for r in d['titles']], ['Method 3', 'Method 1', 'Method 3'])
check('the page shows Method 3 picked', d.get('want'), 3)
check('the event says what Method 3 missed', any('Method 3 saved 2 of 3 titles' in e for e in events), True)
stage = rs.stage_path('Movie', NAME)
check("Method 3's own folder is cleaned up", os.path.exists(os.path.join(stage, rs.M3_DIR)), False)

# 2. picked on the page while the first title rips with Method 1: MakeMKV stops and the whole disc goes in one run;
#    the pick is saved for the next discs
import shutil
shutil.rmtree(stage)
os.remove(rs.DONE_TITLES)                     # a fresh copy of the disc, nothing ripped yet
s = rs.get_settings(); s['method3'] = False; rs.save_settings(s)
plan['bad'], plan['switch_in_m1'] = set(), '3'
d = rip('2')
check('Method 1 stopped on the switch, then one run for the whole disc', log, ['m1 #0', 'all'])
check('MakeMKV was stopped', len(killed), 1)
check('all three made', [r['status'] for r in d['titles']], ['done', 'done', 'done'])
check('Method 3 stays on for the next discs', rs.get_settings().get('method3'), True)

# 3. a disc with a long Play All besides its episodes: Method 3 would rip the Play All too, so it isn't used
pa = {'name': 'X', 'titles': [{'id': 0, 'bytes': 3000}, {'id': 1, 'bytes': 1000}, {'id': 2, 'bytes': 1000}, {'id': 3, 'bytes': 1000}]}
check('not used with a Play All', 'Play All' in rs.m3_skip_reason(pa, {'titles': pa['titles'][1:]}, False), True)
check('used when the picks are (nearly) the whole disc', rs.m3_skip_reason(pa, {'titles': pa['titles']}, False), '')
check('not for a single movie', rs.m3_skip_reason(pa, {'titles': pa['titles'][:1]}, False), 'it has only one title to rip')
check('not for family discs', bool(rs.m3_skip_reason(pa, {'titles': pa['titles']}, True)), True)

# 4. picked on a disc that already has titles ripped: it starts with the next disc and this one goes on as it is
rs.S.update(phase='ripping', disc={'titles': [{'status': 'done'}, {'status': 'ripping'}], 'method': 1})
rs.R.method, rs.R.switch = 1, False
s = rs.get_settings(); s['method3'] = False; rs.save_settings(s)
check('the switch answers', rs.handle_cmd('method', '3'), None)
check('nothing is stopped', (rs.R.method, rs.R.switch), (1, False))
check('the page says it starts with the next disc', 'next disc' in rs.S['disc'].get('m3note', ''), True)
check('saved for the next discs', rs.get_settings().get('method3'), True)
check('picking Method 1 turns it off again', (rs.handle_cmd('method', '1'), rs.get_settings().get('method3'), rs.S['disc'].get('want')), (None, False, 1))

# 5. a file cut off mid-run doesn't count, even if it is big enough
t = disc['titles'][0]
p = os.path.join(tmp, t['file']); open(p, 'wb').write(b'x' * 1000)
check('a whole file counts', rs.m3_complete(p, t, set(), False), True)
check('the file being written when the run stopped does not', rs.m3_complete(p, t, set(), True), False)
check('a title MakeMKV says failed does not', rs.m3_complete(p, t, {0}, False), False)
check("a file that plays shorter than the title does not", (open(p, 'wb').write(b'x' * 999), rs.m3_complete(p, t, set(), False))[1], False)

print('\nall passed' if not bad else '\n%d failed' % bad)
sys.exit(1 if bad else 0)

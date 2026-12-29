#!/usr/bin/env python3
"""The Upscaler page on a phone: the count on the top-bar Upscaler button is a small badge (it used to spill over the
buttons next to it), and the episode list folds each season into one line like 'Season 9 · E35–E47'.
Run: python3 tests/test_ui_phone.py"""
import os, re, sys, json, shutil, subprocess

ui = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'ui.html'), encoding='utf-8').read()
bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


phone = ui[ui.index('@media (max-width:620px){\n'):]
phone = phone[:phone.index('\n}\n')]
check('phone: the count is a badge on the button', bool(re.search(r'\.top \.btn \.cnt\{position:absolute', phone)), True)
check('phone: top-bar buttons hold their badge', 'position:relative' in re.search(r'\.top \.btn\{[^}]*\}', phone).group(0), True)
check('phone: the status gets its own row', bool(re.search(r'\.state\{order:9;flex:1 1 100%', phone)), True)
check('phone: hardware tiles in 3 columns', 'repeat(3,minmax(0,1fr))' in phone, True)
check('fold open/closed survives a refresh', "addEventListener('toggle'" in ui, True)

# the Upscaler button is only there while there's something to upscale (or its page is open)
check('Upscaler button hidden when idle', "$('bUps').hidden=!k&&!$('ups').classList.contains('open')" in ui, True)
check('a hidden button really hides', bool(re.search(r'\[hidden\]\{display:none ?!important', ui)), True)

# epRanges, run in node when it's there
src = re.search(r'function epRanges\(ns\)\{.*?\n\}', ui, re.S).group(0)
node = shutil.which('node')
if node:
    js = src + '\nconsole.log(JSON.stringify([epRanges([37,35,36,47,38,39,40,41,42,43,44,45,46]),epRanges([1]),epRanges([2,3,5,9,10]),epRanges([1,3,5,7]),epRanges([4,4,5])]))'
    out = json.loads(subprocess.run([node, '-e', js], capture_output=True, text=True, timeout=30).stdout)
    check('one run', out[0], 'E35–E47')
    check('one episode', out[1], 'E1')
    check('gaps', out[2], 'E2–E3, E5, E9–E10')
    check('many gaps', out[3], 'E1, E3 and more')
    check('a repeat', out[4], 'E4–E5')
else:
    print('skip epRanges (no node)')

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

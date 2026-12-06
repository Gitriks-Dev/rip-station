#!/usr/bin/env python3
"""Logos come from the logos/ folder next to the app (they are trademarks, so none ship with Rip Station).
Run: python3 tests/test_logos.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-logos-')
os.environ.update(RS_DATA=os.path.join(tmp, 'data'), RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp,
                  RS_LOGOS=os.path.join(tmp, 'logos'))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import ripstation as rs  # noqa: E402

bad = 0


def check(what, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', what, got, '' if ok else ', want %r' % (want,)))


# No logos folder at all: text badges and the plain disc icon
check('no folder', rs.logo_names(), [])
page = rs.page_html()
check('logo list in the page', 'window.LOGOS=[]' in page, True)
check('plain disc icon', rs.DISC_ICON in page, True)
check('no home-screen icon', 'apple-touch-icon' in page, False)
check('marker filled', '<!--ICONS-->' in page, False)

# Some logos
os.makedirs(rs.LOGO_DIR)
for n in ('uhd.png', 'dts.png', 'favicon.png', 'pokeball.webp', 'atmos.svg', 'Bad Name.png', 'notes.txt', '.hidden.png'):
    open(os.path.join(rs.LOGO_DIR, n), 'wb').write(b'x')
check('names', rs.logo_names(), ['atmos', 'dts', 'favicon', 'pokeball', 'uhd'])
check('png', rs.logo_file('uhd'), (os.path.join(rs.LOGO_DIR, 'uhd.png'), 'image/png'))
check('svg', rs.logo_file('atmos')[1], 'image/svg+xml')
check('webp', rs.logo_file('pokeball')[1], 'image/webp')
check('light falls back to normal', rs.logo_file('dts-light'), (os.path.join(rs.LOGO_DIR, 'dts.png'), 'image/png'))
check('missing', rs.logo_file('dtsx'), None)
check('missing light', rs.logo_file('dtsx-light'), None)
check('no climbing out', rs.logo_file('../ripstation'), None)
check('no file types in the name', rs.logo_file('uhd.png'), None)
check('empty', rs.logo_file(''), None)
page = rs.page_html()
check('favicon from the folder', '<link rel="icon" href="/logo/favicon">' in page, True)
check('listed', 'window.LOGOS=["atmos", "dts", "favicon", "pokeball", "uhd"]' in page, True)

# The page itself carries no pictures: no data: images left in ui.html
with open(os.path.join(ROOT, 'ui.html'), encoding='utf-8') as f:
    ui = f.read()
check('no images inside ui.html', any('data:image/' + k in ui for k in ('png', 'webp', 'jpeg')), False)
check('icons marker in ui.html', ui.count('<!--ICONS-->'), 1)

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)

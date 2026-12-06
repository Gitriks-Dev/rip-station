#!/usr/bin/env python3
"""Year lookup: remakes, unreleased films and single matches, with Wikipedia answers recorded on Nov 16, 2026.
Run: python3 tests/test_movie_year.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-year-')
os.environ.update(RS_DATA=tmp, RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

SEARCH = {
    'How to Train Your Dragon film': [
        ('How to Train Your Dragon (2025 film)', 'Film by Dean DeBlois'),
        ('How to Train Your Dragon 2 (2027 film)', 'Upcoming film by Dean DeBlois'),
        ('How to Train Your Dragon (2010 film)', '2010 DreamWorks Animation film'),
        ('How to Train Your Dragon', 'DreamWorks Animation media franchise'),
        ('How to Train Your Dragon: The Hidden World', '2019 DreamWorks Animation film'),
        ('How to Train Your Dragon 2', '2014 film by Dean DeBlois'),
    ],
    'How to Train Your Dragon 2 film': [
        ('How to Train Your Dragon 2 (2027 film)', 'Upcoming film by Dean DeBlois'),
        ('How to Train Your Dragon 2', '2014 film by Dean DeBlois'),
        ('How to Train Your Dragon (2025 film)', 'Film by Dean DeBlois'),
    ],
    'How to Train Your Dragon The Hidden World film': [
        ('How to Train Your Dragon: The Hidden World', '2019 DreamWorks Animation film'),
        ('How to Train Your Dragon 2', '2014 film by Dean DeBlois'),
    ],
    'Top Gun film': [
        ('Top Gun', '1986 film by Tony Scott'),
        ('Top Gun: Maverick', '2022 film by Joseph Kosinski'),
    ],
}
RUNTIME = {
    'How to Train Your Dragon (2025 film)': '125 minutes<ref>x</ref>',
    'How to Train Your Dragon (2010 film)': '98&nbsp;minutes',
}


def fake_http_json(url, timeout=8):
    import urllib.parse
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    if 'gsrsearch' in q:
        rows = SEARCH.get(q['gsrsearch'][0], [])
        return {'query': {'pages': {str(i): {'index': i + 1, 'title': t, 'description': d} for i, (t, d) in enumerate(rows)}}}
    pages = []
    for t in q['titles'][0].split('|'):
        if t in RUNTIME:
            pages.append({'title': t, 'revisions': [{'slots': {'main': {'content': '{{Infobox film\n| runtime = %s\n}}' % RUNTIME[t]}}}]})
    return {'query': {'pages': pages}}


rs.http_json = fake_http_json
rs.add_event = lambda *a, **k: None

checks = [
    ('How to Train Your Dragon', 98 * 60 + 20, 2010),     # animated original on the disc
    ('How to Train Your Dragon', 125 * 60 + 40, 2025),    # live-action remake on the disc
    ('How to Train Your Dragon 2', 102 * 60, 2014),       # 2027 is not out yet
    ('How to Train Your Dragon The Hidden World', 104 * 60, 2019),
    ('Top Gun', 110 * 60, 1986),
    ('How to Train Your Dragon', None, 2025),             # no length known: falls back to the top match
]
bad = 0
for name, dur, want in checks:
    got = rs.movie_year(name, dur)
    ok = got == want
    bad += not ok
    print('%s %s (%s min) -> %s, want %s' % ('ok  ' if ok else 'FAIL', name, round(dur / 60) if dur else '-', got, want))
sys.exit(1 if bad else 0)

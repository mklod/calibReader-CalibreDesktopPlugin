# Last modified: 2026-12-10--2106
#
# test_annotations_sync.py — the plugin's ONE sync run (sync_core.sync_library, what the
# button and the automatic sync call) brings the app's highlights and notes into a REAL
# throwaway calibre library, where calibre's viewer and Browse annotations read them
# (user type "local", user "viewer"). Imports nothing but sync_core, so the same file run
# against a plugin without 1.8.0 is the RED: no highlights reach calibre.
#
# Copyright (C) 2026 CalibReader
# This program is free software: you can redistribute it and/or modify it under the terms of the GNU General
# Public License as published by the Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. It is distributed WITHOUT ANY WARRANTY; see the LICENSE file for details.

import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

TESTS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TESTS)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from sync_core import sync_library  # noqa: E402

try:
    import calibre  # noqa: F401
    HAVE_CALIBRE = True
except ImportError:
    HAVE_CALIBRE = False

BODY = ('<p>It was a bright cold day in April, and the clocks were striking thirteen.</p>\n'
        '<p>Winston Smith, his chin nuzzled into his breast, slipped quickly through.</p>')
CHAPTER = ('<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml">\n'
           '<head><title>One</title></head>\n<body>\n' + BODY + '\n</body>\n</html>\n')
# The chapter's text as the reader counts it: the body's text nodes in order.
TEXT = ('\nIt was a bright cold day in April, and the clocks were striking thirteen.\n'
        'Winston Smith, his chin nuzzled into his breast, slipped quickly through.\n')


def make_epub(path):
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr(zipfile.ZipInfo('mimetype'), 'application/epub+zip')
        z.writestr('META-INF/container.xml', '<?xml version="1.0"?><container version="1.0" '
                   'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                   '</rootfiles></container>')
        z.writestr('OEBPS/content.opf', '<?xml version="1.0" encoding="utf-8"?>\n<package '
                   'xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id"><metadata '
                   'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Fixture</dc:title><dc:identifier '
                   'id="id">urn:uuid:fixture-sync</dc:identifier><dc:language>en</dc:language></metadata>'
                   '<manifest><item id="c1" href="Text/one.xhtml" media-type="application/xhtml+xml"/>'
                   '</manifest><spine><itemref idref="c1"/></spine></package>')
        z.writestr('OEBPS/Text/one.xhtml', CHAPTER)


def highlight(uuid, quote, ts, notes=None):
    i = TEXT.index(quote)
    j = i + len(quote)
    d = {'uuid': uuid, 'type': 'highlight', 'timestamp': ts, 'spine_index': 0,
         'spine_name': 'OEBPS/Text/one.xhtml', 'cr_start': i, 'cr_end': j, 'highlighted_text': quote,
         'cr_before': TEXT[max(0, i - 32):i], 'cr_after': TEXT[j:j + 32],
         'style': {'type': 'builtin', 'kind': 'color', 'which': 'yellow'}, 'cr_created': ts}
    if notes:
        d['notes'] = notes
    return d


class FixtureTests(unittest.TestCase):
    """Runs everywhere: TEXT is the chapter body's text nodes in order (what the app counts)."""

    def test_text_is_the_body_text(self):
        from html.parser import HTMLParser

        class P(HTMLParser):
            inside, parts = False, []

            def handle_starttag(self, tag, attrs):
                self.inside = self.inside or tag == 'body'

            def handle_endtag(self, tag):
                self.inside = self.inside and tag != 'body'

            def handle_data(self, data):
                if self.inside:
                    self.parts.append(data)
        p = P()
        p.feed(CHAPTER)
        self.assertEqual(''.join(p.parts), TEXT)


@unittest.skipUnless(HAVE_CALIBRE, 'needs calibre (tests/run_calibre.sh)')
class SyncBringsHighlightsTests(unittest.TestCase):

    def setUp(self):
        from calibre.db.legacy import LibraryDatabase
        from calibre.ebooks.metadata.book.base import Metadata
        self.tmp = tempfile.mkdtemp(prefix='cr-annot-sync-')
        self.lib = os.path.join(self.tmp, 'lib')
        os.mkdir(self.lib)
        epub = os.path.join(self.tmp, 'fixture.epub')
        make_epub(epub)
        self.legacy = LibraryDatabase(self.lib)
        self.db = self.legacy.new_api
        ids, _ = self.db.add_books([(Metadata('Fixture Book', ['Test Author']), {'EPUB': epub})])
        self.book_id = ids[0]
        self.uuid = self.db.field_for('uuid', self.book_id)

    def tearDown(self):
        self.legacy.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, items):
        with open(os.path.join(self.lib, 'CalibReader_annotations.json'), 'w') as f:
            json.dump({'schema': 1, 'updated_at': '2026-12-10T10:00:00Z', 'books': {self.uuid: items}}, f)

    def viewer_highlights(self):
        amap = self.db.annotations_map_for_book(self.book_id, 'EPUB', user_type='local', user='viewer')
        return sorted((h for h in amap.get('highlight', ()) if not h.get('removed')), key=lambda h: h['uuid'])

    def test_sync_brings_highlights_and_notes_into_calibre_and_removes_deleted_ones(self):
        self.write([highlight('cr-1', 'clocks were striking thirteen', '2026-12-10T10:00:00.000Z'),
                    highlight('cr-2', 'chin nuzzled into his breast', '2026-12-10T10:00:01.000Z', notes='Note A')])
        sync_library(self.db, self.lib, {})
        got = self.viewer_highlights()
        self.assertEqual([h['uuid'] for h in got], ['cr-1', 'cr-2'],
                         'the app\'s highlights are in calibre (local / viewer) after one sync')
        self.assertEqual([h['highlighted_text'] for h in got],
                         ['clocks were striking thirteen', 'chin nuzzled into his breast'])
        self.assertEqual(got[1].get('notes'), 'Note A')
        for h in got:
            self.assertTrue(h['start_cfi'].startswith('/2/4/') and h['end_cfi'].startswith('/2/4/'), h)
            self.assertEqual((h['spine_name'], h['spine_index']), ('OEBPS/Text/one.xhtml', 0))
        # Browse annotations' search
        hits = self.db.search_annotations('nuzzled', annotation_type='highlight', ignore_removed=True)
        self.assertEqual([r['book_id'] for r in hits], [self.book_id])
        # a second sync adds nothing
        rows = list(self.db.all_annotations_for_book(self.book_id))
        sync_library(self.db, self.lib, {})
        self.assertEqual(list(self.db.all_annotations_for_book(self.book_id)), rows, 'no duplicates')
        # deleted in the app -> gone from calibre at the next sync
        self.write([{'uuid': 'cr-1', 'type': 'highlight', 'timestamp': '2026-12-10T11:00:00.000Z', 'removed': True},
                    highlight('cr-2', 'chin nuzzled into his breast', '2026-12-10T10:00:01.000Z', notes='Note A')])
        sync_library(self.db, self.lib, {})
        self.assertEqual([h['uuid'] for h in self.viewer_highlights()], ['cr-2'])
        self.assertEqual(self.db.annotation_count_for_book(self.book_id), 1)


if __name__ == '__main__':
    unittest.main()

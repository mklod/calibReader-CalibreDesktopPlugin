# Last modified: 2026-12-10--2144
#
# test_annotations_export.py — CalibReader's highlights and notes into calibre (1.8.0).
#
#   python3 tests/run_tests.py     the pure parts (placing a quote, the merge plan)
#   tests/run_calibre.sh           everything, under calibre's own python: the page as the
#                                  viewer builds it, the CFIs (decoded back by a mirror of
#                                  calibre's read_book/cfi.pyj decode), and the merge into a
#                                  REAL throwaway calibre library (LibraryDatabase in a temp dir)
#
# The "app" side of each case is made the way the app makes it: the chapter's text as the
# reader counts it comes from kobo_position.ChapterText (the plugin's parity copy of the
# app's count, spacer collapse included), the offsets are UTF-16 units into that text, and
# the context is its 32 characters before and after.
#
# Copyright (C) 2026 CalibReader
# This program is free software: you can redistribute it and/or modify it under the terms of the GNU General
# Public License as published by the Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. It is distributed WITHOUT ANY WARRANTY; see the LICENSE file for details.

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile

TESTS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TESTS)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import annotations_export as ax  # noqa: E402
from kobo_position import ChapterText  # noqa: E402

try:
    import calibre  # noqa: F401
    HAVE_CALIBRE = True
except ImportError:
    HAVE_CALIBRE = False

CTX = 32


def app_highlight(html, quote, nth=0, uuid='hl-1', ts='2026-12-10T10:00:00.000Z', **extra):
    '''An app highlight of the nth occurrence of `quote` in the chapter, as the app makes it.'''
    t = ChapterText(html).text
    i = -1
    for _ in range(nth + 1):
        i = t.index(quote, i + 1)
    j = i + len(quote)
    item = {'uuid': uuid, 'type': 'highlight', 'timestamp': ts, 'spine_index': 0,
            'cr_start': ax.u16len(t[:i]), 'cr_end': ax.u16len(t[:j]), 'highlighted_text': quote,
            'cr_before': t[max(0, i - CTX):i], 'cr_after': t[j:j + CTX],
            'style': {'type': 'builtin', 'kind': 'color', 'which': 'yellow'}, 'cr_created': ts}
    item.update(extra)
    return item


def xhtml(body, head='<title>t</title>'):
    return ('<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml">\n'
            '<head>' + head + '</head>\n<body>\n' + body + '\n</body>\n</html>\n')


# -- pure: placing a quote -------------------------------------------------------------

class LocateTests(unittest.TestCase):

    def test_exact_offsets_when_the_text_there_is_the_quote(self):
        html = xhtml('<p>It was a bright cold day in April.</p>\n<p>The clocks were striking thirteen.</p>')
        it = app_highlight(html, 'clocks were striking')
        text = ChapterText(html).text
        s, e, how = ax.locate(text, it['cr_start'], it['cr_end'], it['highlighted_text'], it['cr_before'], it['cr_after'])
        self.assertEqual((text[s:e], how), ('clocks were striking', 'offsets'))

    def test_after_spacer_paragraphs_the_quote_is_found_again(self):
        # the app's count has no NBSPs of the spacers; the file's text does
        body = ('<p>First part ends here.</p>\n<p>&nbsp;</p>\n<p>&nbsp;</p>\n'
                '<p>Second part: the clocks were striking thirteen.</p>')
        html = xhtml(body)
        it = app_highlight(html, 'clocks were striking')
        file_text = 'First part ends here.\n \n \nSecond part: the clocks were striking thirteen.'
        self.assertNotEqual(file_text[it['cr_start']:it['cr_end']], 'clocks were striking',
                            'VALIDITY: the app offsets are shifted against the file')
        s, e, how = ax.locate(file_text, it['cr_start'], it['cr_end'], it['highlighted_text'],
                              it['cr_before'], it['cr_after'])
        self.assertEqual((file_text[s:e], how), ('clocks were striking', 'quote'))

    def test_a_repeated_quote_goes_where_its_context_fits(self):
        body = ('<p>He said nevermore, quoth the raven, at the door.</p>\n'
                '<p>She said nevermore, quoth the raven, at the window.</p>')
        html = xhtml(body)
        text = ChapterText(html).text
        it = app_highlight(html, 'nevermore, quoth the raven', nth=1)
        it['cr_start'] += 3                     # offsets off (as after a spacer): context decides
        it['cr_end'] += 3
        s, e, how = ax.locate(text, it['cr_start'], it['cr_end'], it['highlighted_text'], it['cr_before'], it['cr_after'])
        self.assertEqual(how, 'quote')
        self.assertEqual(text[s - 9:s], 'She said ')

    def test_two_places_that_fit_equally_are_skipped(self):
        line = '<p>The same sentence again and again, word for word, here.</p>\n'
        html = xhtml(line * 3)
        text = ChapterText(html).text
        it = app_highlight(html, 'again and again', nth=1)
        s, e, why = ax.locate(text, 9999, 10010, it['highlighted_text'], it['cr_before'][-5:], it['cr_after'][:5])
        self.assertEqual((s, e, why), (None, None, ax.AMBIGUOUS))

    def test_a_quote_that_is_not_there_is_skipped(self):
        s, e, why = ax.locate('Nothing like it here.', 0, 5, 'Something else entirely', '', '')
        self.assertEqual((s, e, why), (None, None, ax.NO_QUOTE))

    def test_a_long_quote_found_once_is_taken_even_if_its_context_changed(self):
        text = 'A new edition. The clocks were striking thirteen o\'clock. Fin.'
        s, e, how = ax.locate(text, 500, 520, 'clocks were striking thirteen', 'old before', 'old after')
        self.assertEqual((text[s:e], how), ('clocks were striking thirteen', 'quote'))

    def test_a_short_quote_found_once_without_its_context_is_skipped(self):
        s, e, why = ax.locate('a cat sat', 50, 53, 'cat', 'zzz', 'yyy')
        self.assertIsNone(s)

    def test_offsets_are_utf16_units(self):
        text = 'Emoji \U0001F600 then the words to mark.'
        i = text.index('words')
        u = ax.u16len(text[:i])
        self.assertEqual(u, i + 1)              # the emoji is two UTF-16 units
        s, e, how = ax.locate(text, u, u + 5, 'words', text[i - 9:i], text[i + 5:i + 15])
        self.assertEqual((text[s:e], how), ('words', 'offsets'))

    def test_the_span_is_trimmed_of_blanks(self):
        text = 'one two  three four'
        s, e, how = ax.locate(text, 3, 10, ' two  t', 'one', 'hree four')
        self.assertEqual(text[s:e], 'two  t')


class PlanTests(unittest.TestCase):

    def item(self, uuid, ts, **kw):
        d = {'uuid': uuid, 'type': 'highlight', 'timestamp': ts}
        d.update(kw)
        return d

    def test_plan(self):
        existing = {'highlight': [
            self.item('same', '2026-12-10T10:00:00.000Z'),
            self.item('calnewer', '2026-12-10T12:00:00.000Z', notes='edited in calibre'),
            self.item('appnewer', '2026-12-10T09:00:00.000Z'),
            self.item('killme', '2026-12-10T09:00:00.000Z'),
            self.item('gonealready', '2026-12-10T09:00:00.000Z', removed=True),
        ]}
        items = [
            self.item('new', '2026-12-10T10:00:00.000Z'),
            self.item('same', '2026-12-10T10:00:00.000Z'),
            self.item('calnewer', '2026-12-10T11:00:00.000Z'),
            self.item('appnewer', '2026-12-10T10:00:00.000Z', notes='edited in the app'),
            self.item('killme', '2026-12-10T10:00:00.000Z', removed=True),
            self.item('neverexported', '2026-12-10T10:00:00.000Z', removed=True),
            self.item('gonealready', '2026-12-10T10:00:00.000Z', removed=True),
        ]
        live, gone = ax.plan_book(existing, items)
        self.assertEqual(sorted(i['uuid'] for i in live), ['appnewer', 'new'])
        self.assertEqual(gone, [{'type': 'highlight', 'uuid': 'killme', 'timestamp': '2026-12-10T10:00:00.000Z',
                                 'removed': True}])

    def test_only_highlights_with_a_uuid_and_a_readable_stamp(self):
        entries = [
            {'uuid': 'a', 'type': 'highlight', 'timestamp': '2026-12-10T10:00:00.000Z'},
            {'cr_uuid': 'b', 'type': 'bookmark', 'title': 'x', 'timestamp': '2026-12-10T10:00:00.000Z'},
            {'type': 'highlight', 'timestamp': '2026-12-10T10:00:00.000Z'},
            {'uuid': 'c', 'type': 'highlight', 'timestamp': 'yesterday'},
            {'uuid': 'd', 'timestamp': '2026-12-10T10:00:00.000Z'},     # no type = a highlight (the app's decode)
            'junk',
        ]
        self.assertEqual([e['uuid'] for e in ax.app_highlights(entries)], ['a', 'd'])

    def test_a_file_that_does_not_parse_is_a_note_not_a_crash(self):
        d = tempfile.mkdtemp()
        try:
            self.assertEqual(ax.load_annotations(d), (None, None))
            with open(os.path.join(d, ax.ANNOTATIONS_FILE), 'w') as f:
                f.write('{"books": ')
            books, err = ax.load_annotations(d)
            self.assertIsNone(books)
            self.assertIn('could not be read', err)
        finally:
            shutil.rmtree(d)


# -- calibre: the page, the CFIs, the merge --------------------------------------------

def make_epub(path, chapters, linear=None, cover=None, ncx=None):
    '''chapters = [(name, xhtml)]. linear = {name: 'no'}. cover = (page name, image name).'''
    linear = linear or {}
    manifest, spine = [], []
    for n, (name, _) in enumerate(chapters):
        manifest.append('<item id="c{}" href="{}" media-type="application/xhtml+xml"/>'.format(n, name))
        lin = ' linear="no"' if linear.get(name) == 'no' else ''
        spine.append('<itemref idref="c{}"{}/>'.format(n, lin))
    meta = ''
    if cover:
        manifest.append('<item id="cover-image" href="{}" media-type="image/png"/>'.format(cover[1]))
        meta = '<meta name="cover" content="cover-image"/>'
    if ncx:
        manifest.append('<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>')
    opf = ('<?xml version="1.0" encoding="utf-8"?>\n<package xmlns="http://www.idpf.org/2007/opf" version="2.0" '
           'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           '<dc:title>Fixture</dc:title><dc:identifier id="id">urn:uuid:fixture</dc:identifier>'
           '<dc:language>en</dc:language>' + meta + '</metadata><manifest>' + ''.join(manifest) +
           '</manifest><spine' + (' toc="ncx"' if ncx else '') + '>' + ''.join(spine) + '</spine>'
           + ('<guide><reference type="cover" title="Cover" href="{}"/></guide>'.format(cover[0]) if cover else '')
           + '</package>')
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr(zipfile.ZipInfo('mimetype'), 'application/epub+zip')
        z.writestr('META-INF/container.xml', '<?xml version="1.0"?><container version="1.0" '
                   'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="content.opf" media-type="application/oebps-package+xml"/>'
                   '</rootfiles></container>')
        z.writestr('content.opf', opf)
        for name, html in chapters:
            z.writestr(name, html)
        if cover:
            z.writestr(cover[1], PNG)
        if ncx:
            points = ''.join('<navPoint id="n{0}" playOrder="{0}"><navLabel><text>{1}</text></navLabel>'
                             '<content src="{2}"/></navPoint>'.format(i + 1, t, src) for i, (t, src) in enumerate(ncx))
            z.writestr('toc.ncx', '<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" '
                       'version="2005-1"><head/><docTitle><text>Fixture</text></docTitle><navMap>'
                       + points + '</navMap></ncx>')


PNG = bytes.fromhex('89504e470d0a1a0a0000000d4948445200000001000000010806000000'
                    '1f15c4890000000d49444154789c6300010000050001a5f645400000000049454e44ae426082')


def decode(page, cfi):
    '''A mirror of calibre's read_book/cfi.pyj decode over the page as the viewer builds
    it: the position in page.text the CFI names.'''
    steps = re.findall(r'/(\d+)(\[(?:[^\]^]|\^.)*\])?', cfi.split(':')[0])
    offset = int(cfi.rpartition(':')[2])
    node = None
    for n, (target, assertion) in enumerate(steps):
        target = int(target)
        if assertion:
            idv = re.sub(r'\^(.)', r'\1', assertion[1:-1])
            if page.ids.get(idv) == 1:
                node = next(el for el in page.root.iter() if isinstance(el.tag, str) and el.get('id') == idv)
                continue
        if node is None:
            assert target == 2, cfi
            node = page.root
            continue
        if target % 2 == 0:
            node = page.element_children(node)[target // 2 - 1]
        else:
            assert n == len(steps) - 1, 'a text step is last'
            node = ('text', node)
    # the last step named the first child: a text node of P, or P's first element
    if isinstance(node, tuple):
        parent, start_at = node[1], None
    else:
        parent, start_at = node.getparent(), node
    started = start_at is None
    for t, owner, is_tail in page.direct_text(parent):
        if not started:
            # text nodes before the first element are not counted from an element step
            if is_tail and (owner is start_at or _after(parent, owner, start_at)):
                started = True
            else:
                continue
        L = ax.u16len(t)
        if offset <= L:
            idx = ax.u16_to_index(t, offset)
            for start, s, o, tail in page.segments:
                if o is owner and tail == is_tail:
                    return start + idx
            raise AssertionError('segment not found')
        offset -= L
    raise AssertionError('offset out of range: ' + cfi)


def _after(parent, a, b):
    kids = list(parent)
    return kids.index(a) >= kids.index(b)


@unittest.skipUnless(HAVE_CALIBRE, 'needs calibre (tests/run_calibre.sh)')
class PageTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='cr-annot-')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def book(self, chapters, **kw):
        path = os.path.join(self.tmp, 'b{}.epub'.format(len(os.listdir(self.tmp))))
        make_epub(path, chapters, **kw)
        return ax.Book(path)

    def check(self, book, item, expect_text, expect_how=None):
        annot, how = ax.place(book, item)
        self.assertIsNotNone(annot, how)
        if expect_how:
            self.assertEqual(how, expect_how)
        page = book.page(annot['spine_name'])
        s, e = decode(page, annot['start_cfi']), decode(page, annot['end_cfi'])
        self.assertEqual(page.text[s:e], expect_text, (annot['start_cfi'], annot['end_cfi']))
        return annot

    def test_inline_formatting_start_in_a_tail_end_inside_italics(self):
        html = xhtml('<div>\n<p>Hello <i>big wide</i> world, <b>bold</b> end.</p>\n</div>')
        with self.book([('ch1.xhtml', html)]) as b:
            a = self.check(b, app_highlight(html, 'world, bold en', spine_name='ch1.xhtml'), 'world, bold en', 'offsets')
            self.assertEqual(a['start_cfi'], '/2/4/2/2/1:7')    # body /4, div /2, p /2, text chunk 'Hello ' + ' world, '
            self.check(b, app_highlight(html, 'big wi', uuid='h2', spine_name='ch1.xhtml'), 'big wi')
            a3 = self.check(b, app_highlight(html, 'Hello big', uuid='h3', spine_name='ch1.xhtml'), 'Hello big')
            self.assertTrue(a3['end_cfi'].startswith('/2/4/2/2/2/1:'), a3['end_cfi'])

    def test_a_start_right_after_an_inline_element(self):
        # calibre decodes an offset that lands on a text-node boundary to the END of the
        # earlier node (read_book/cfi.pyj node_for_text_offset: offset <= length), i.e.
        # BEFORE the <em>: "and Lantern" must not come back as " The Glass Road, Salt Year,
        # and Lantern" (found by the corpus sweep on an About-the-author page).
        html = xhtml('<p>The author of six novels, including <em> The Glass Road, Salt Year, </em>and '
                     '<em>Lantern. </em>His latest novel is <em>Driftwood</em>.</p>')
        with self.book([('ch1.xhtml', html)]) as b:
            self.check(b, app_highlight(html, 'and Lantern. His latest novel is', spine_name='ch1.xhtml'),
                       'and Lantern. His latest novel is')
            self.check(b, app_highlight(html, 'His latest', uuid='h2', spine_name='ch1.xhtml'), 'His latest')
            self.check(b, app_highlight(html, 'Lantern', uuid='h3', spine_name='ch1.xhtml'), 'Lantern')
        html = xhtml('<p>line one<br/>line two</p>')
        with self.book([('ch1.xhtml', html)]) as b:
            self.check(b, app_highlight(html, 'line two', spine_name='ch1.xhtml'), 'line two')

    def test_unique_ids_become_assertions_duplicates_do_not(self):
        html = xhtml('<p id="a(1)">One two three.</p><p id="dup">Four five.</p><p id="dup">Six seven.</p>')
        with self.book([('ch1.xhtml', html)]) as b:
            a = self.check(b, app_highlight(html, 'two three', spine_name='ch1.xhtml'), 'two three')
            self.assertEqual(a['start_cfi'], '/2/4/2[a^(1^)]/1:4')
            a = self.check(b, app_highlight(html, 'seven', uuid='h2', spine_name='ch1.xhtml'), 'seven')
            self.assertEqual(a['start_cfi'], '/2/4/6/1:4')

    def test_a_body_level_meta_is_not_counted(self):
        html = xhtml('<meta name="x" content="y"/>\n<p>Alpha beta.</p>\n<p>Gamma delta.</p>')
        with self.book([('ch1.xhtml', html)]) as b:
            a = self.check(b, app_highlight(html, 'delta', spine_name='ch1.xhtml'), 'delta')
            self.assertTrue(a['start_cfi'].startswith('/2/4/4/'), a['start_cfi'])

    def test_a_comment_inside_a_paragraph(self):
        html = xhtml('<p>Before the <!-- a note --> comment and after it.</p>')
        with self.book([('ch1.xhtml', html)]) as b:
            self.check(b, app_highlight(html, 'comment and after', spine_name='ch1.xhtml'), 'comment and after')

    def test_spacers_before_the_highlight(self):
        html = xhtml('<p>Part one.</p>\n<p>&#160;</p>\n<p class="s">&nbsp;</p>\n<p>Part two: the quick brown fox.</p>')
        with self.book([('ch1.xhtml', html)]) as b:
            self.check(b, app_highlight(html, 'quick brown', spine_name='ch1.xhtml'), 'quick brown', 'quote')

    def test_utf16_offsets_in_the_cfi(self):
        html = xhtml('<p>Smile \U0001F600 and then the words.</p>')
        with self.book([('ch1.xhtml', html)]) as b:
            a = self.check(b, app_highlight(html, 'the words', spine_name='ch1.xhtml'), 'the words', 'offsets')
            self.assertEqual(a['start_cfi'], '/2/4/2/1:{}'.format(len('Smile ') + 2 + len(' and then ')))

    def test_non_linear_items_move_last_in_calibre(self):
        c1 = xhtml('<p>Chapter one text.</p>')
        notes = xhtml('<p>Endnotes text here.</p>')
        c2 = xhtml('<p>Chapter two holds the quote we want.</p>')
        chapters = [('c1.xhtml', c1), ('notes.xhtml', notes), ('c2.xhtml', c2)]
        with self.book(chapters, linear={'notes.xhtml': 'no'}) as b:
            self.assertEqual(b.spine, ['c1.xhtml', 'c2.xhtml', 'notes.xhtml'])
            it = app_highlight(c2, 'the quote', spine_index=2, spine_name='c2.xhtml')
            a = self.check(b, it, 'the quote')
            self.assertEqual(a['spine_index'], 1)
            # without spine_name: the app's index (OPF order) still finds the file
            it = app_highlight(c2, 'the quote', uuid='h2', spine_index=2)
            self.assertEqual(self.check(b, it, 'the quote')['spine_name'], 'c2.xhtml')

    def test_the_page_calibre_shows_as_its_cover_is_skipped(self):
        # calibre's viewer replaces only an image-only first page or a page marked as the
        # cover with its own cover template (render_book.create_cover_page, find_epub_cover);
        # a cover page that also has text keeps it, so a highlight there is placed
        cover = xhtml('<div><img src="cover.png" alt="Cover text"/></div><p>Cover caption words.</p>')
        c1 = xhtml('<p>Real text.</p>')
        with self.book([('titlepage.xhtml', cover), ('c1.xhtml', c1)], cover=('titlepage.xhtml', 'cover.png')) as b:
            self.assertIsNone(b.cover_page, 'VALIDITY: calibre keeps a cover page that has text')
            self.check(b, app_highlight(cover, 'caption words', spine_name='titlepage.xhtml'), 'caption words')
            b.cover_page = 'titlepage.xhtml'        # as find_epub_cover names a replaced page
            annot, why = ax.place(b, app_highlight(cover, 'caption words', spine_name='titlepage.xhtml'))
            self.assertEqual((annot, why), (None, ax.COVER_PAGE))
        image_only = xhtml('<div><img src="cover.png" alt=""/></div>')
        with self.book([('cover.xhtml', image_only), ('c1.xhtml', c1)], cover=('cover.xhtml', 'cover.png')) as b:
            self.assertEqual(b.cover_page, 'cover.xhtml', 'calibre replaces an image-only first page')

    def test_chapter_titles_for_calibre(self):
        c1 = xhtml('<h1>One</h1><p>First words.</p>')
        c2 = xhtml('<h1>Two</h1><p>Second words.</p>')
        with self.book([('c1.xhtml', c1), ('c2.xhtml', c2)], ncx=[('Chapter One', 'c1.xhtml'), ('Chapter Two', 'c2.xhtml')]) as b:
            a = self.check(b, app_highlight(c2, 'Second', spine_name='c2.xhtml'), 'Second')
            self.assertEqual(a['toc_family_titles'], ['Chapter Two'])

    def test_notes_and_style(self):
        html = xhtml('<p>Some words to mark.</p>')
        with self.book([('ch1.xhtml', html)]) as b:
            a = self.check(b, app_highlight(html, 'words', spine_name='ch1.xhtml', notes='My note',
                                            style={'type': 'builtin', 'kind': 'color', 'which': 'mauve'}), 'words')
            self.assertEqual(a['notes'], 'My note')
            self.assertEqual(a['style'], {'type': 'builtin', 'kind': 'color', 'which': 'yellow'})
            self.assertEqual(set(a), {'type', 'uuid', 'timestamp', 'highlighted_text', 'start_cfi', 'end_cfi',
                                      'spine_name', 'spine_index', 'style', 'notes'})


@unittest.skipUnless(HAVE_CALIBRE, 'needs calibre (tests/run_calibre.sh)')
class LibraryMergeTests(unittest.TestCase):
    '''export_annotations into a REAL throwaway calibre library.'''

    CH1 = xhtml('<p>It was a bright cold day in April, and the clocks were striking thirteen.</p>\n'
                '<p>&#160;</p>\n<p>Winston Smith, his chin nuzzled into his breast, slipped quickly.</p>')

    def setUp(self):
        from calibre.db.legacy import LibraryDatabase
        from calibre.ebooks.metadata.book.base import Metadata
        self.tmp = tempfile.mkdtemp(prefix='cr-annot-lib-')
        self.lib = os.path.join(self.tmp, 'lib')
        os.mkdir(self.lib)
        epub = os.path.join(self.tmp, 'fixture.epub')
        make_epub(epub, [('ch1.xhtml', self.CH1)])
        self.legacy = LibraryDatabase(self.lib)
        self.db = self.legacy.new_api
        ids, _ = self.db.add_books([(Metadata('Fixture Book', ['Test Author']), {'EPUB': epub})])
        self.book_id = ids[0]
        self.uuid = self.db.field_for('uuid', self.book_id)
        # a second book with no EPUB: never touched
        ids, _ = self.db.add_books([(Metadata('No EPUB', ['Test Author']), {})])
        self.other = ids[0]

    def tearDown(self):
        self.legacy.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, items, key=None):
        with open(os.path.join(self.lib, ax.ANNOTATIONS_FILE), 'w') as f:
            json.dump({'schema': 1, 'updated_at': '2026-12-10T10:00:00Z', 'books': {(key or self.uuid).upper(): items}}, f)

    def live(self):
        return [a['annotation'] for a in self.db.all_annotations_for_book(self.book_id)
                if not a['annotation'].get('removed')]

    def rows(self):
        return list(self.db.all_annotations_for_book(self.book_id))

    def test_add_then_no_duplicates_then_delete(self):
        a = app_highlight(self.CH1, 'clocks were striking thirteen', uuid='u-1', spine_name='ch1.xhtml')
        b = app_highlight(self.CH1, 'chin nuzzled', uuid='u-2', spine_name='ch1.xhtml', notes='a note')
        self.write([a, b])
        res = ax.export_annotations(self.db, self.lib)
        self.assertEqual((res.added, res.removed, res.books, res.skipped), (2, 0, 1, {}))
        self.assertEqual(sorted(x['uuid'] for x in self.live()), ['u-1', 'u-2'])
        hl = {x['uuid']: x for x in self.live()}
        self.assertEqual(hl['u-2']['notes'], 'a note')
        # Browse annotations searches with calibre's own full-text search
        found = self.db.search_annotations('nuzzled', annotation_type='highlight', ignore_removed=True)
        self.assertEqual([r['book_id'] for r in found], [self.book_id])
        # a second sync: nothing new, no duplicates
        before = self.rows()
        res = ax.export_annotations(self.db, self.lib)
        self.assertEqual((res.added, res.removed, res.books), (0, 0, 0))
        self.assertEqual(self.rows(), before)
        # deleted in the app: removed on the next sync
        tomb = {'uuid': 'u-1', 'type': 'highlight', 'timestamp': '2026-12-10T11:00:00.000Z', 'removed': True}
        self.write([tomb, b])
        res = ax.export_annotations(self.db, self.lib)
        self.assertEqual((res.added, res.removed), (0, 1))
        self.assertEqual([x['uuid'] for x in self.live()], ['u-2'])
        self.assertEqual(list(self.db.search_annotations('striking', annotation_type='highlight', ignore_removed=True)), [])
        self.assertEqual(self.db.annotation_count_for_book(self.book_id), 1)

    def test_a_calibre_edit_made_later_is_kept_an_app_edit_made_later_wins(self):
        a = app_highlight(self.CH1, 'bright cold day', uuid='u-1', spine_name='ch1.xhtml')
        self.write([a])
        ax.export_annotations(self.db, self.lib)
        mine = dict(self.live()[0], notes='written in calibre', timestamp='2026-12-10T12:00:00.000Z')
        self.db.merge_annotations_for_book(self.book_id, 'EPUB', [mine])
        self.write([dict(a, notes='older app note', timestamp='2026-12-10T11:00:00.000Z')])
        ax.export_annotations(self.db, self.lib)
        self.assertEqual(self.live()[0]['notes'], 'written in calibre')
        self.write([dict(a, notes='newest app note', timestamp='2026-12-10T13:00:00.000Z')])
        res = ax.export_annotations(self.db, self.lib)
        self.assertEqual(res.added, 1)
        self.assertEqual(self.live()[0]['notes'], 'newest app note')
        self.assertEqual(len(self.rows()), 1)

    def test_what_cannot_be_placed_is_skipped_and_named(self):
        bad = dict(app_highlight(self.CH1, 'bright cold day', uuid='u-x', spine_name='ch1.xhtml'),
                   highlighted_text='words that are not in this book at all', cr_before='', cr_after='')
        self.write([bad])
        res = ax.export_annotations(self.db, self.lib)
        self.assertEqual(res.added, 0)
        self.assertEqual(res.skipped, {'Fixture Book': {ax.NO_QUOTE: 1}})
        self.assertEqual(self.rows(), [])
        self.assertIn('Fixture Book', '\n'.join(res.lines()))

    def test_books_not_in_the_library_or_without_an_epub_are_left_alone(self):
        a = app_highlight(self.CH1, 'bright cold day', uuid='u-1', spine_name='ch1.xhtml')
        with open(os.path.join(self.lib, ax.ANNOTATIONS_FILE), 'w') as f:
            json.dump({'books': {'not-a-book-here': [a], self.db.field_for('uuid', self.other): [a]}}, f)
        res = ax.export_annotations(self.db, self.lib)
        self.assertEqual((res.added, res.books), (0, 0))
        self.assertEqual(list(self.db.all_annotations_for_book(self.other)), [])

    def test_what_cannot_be_placed_is_not_opened_again_nor_holds_up_other_books(self):
        # A book whose highlight cannot be placed stays "to do" against calibre. It must not be opened
        # (extracted) again on every automatic sync, which runs each time the app's files change, nor
        # count against the per-run cap: with 25 such books every run stopped at the cap, started again
        # 4 s later, and the books after them never synced.
        from calibre.ebooks.metadata.book.base import Metadata
        ids, _ = self.db.add_books([(Metadata('Second Book', ['Test Author']),
                                     {'EPUB': os.path.join(self.tmp, 'fixture.epub')})])
        second = self.db.field_for('uuid', ids[0])
        bad = dict(app_highlight(self.CH1, 'bright cold day', uuid='u-x', spine_name='ch1.xhtml'),
                   highlighted_text='words that are not in this book at all', cr_before='', cr_after='')
        good = app_highlight(self.CH1, 'chin nuzzled', uuid='u-2', spine_name='ch1.xhtml')

        def write(bad_item):
            with open(os.path.join(self.lib, ax.ANNOTATIONS_FILE), 'w') as f:
                json.dump({'books': {self.uuid: [bad_item], second: [good]}}, f)
        write(bad)
        bad_path = self.db.format_abspath(self.book_id, 'EPUB')
        opened = []

        def counting(path, log=None):
            opened.append(path)
            return ax.Book(path, log)

        for _ in range(3):
            res = ax.export_annotations(self.db, self.lib, max_books=1, open_book=counting)
        self.assertFalse(res.more)
        self.assertEqual([a['annotation']['uuid'] for a in self.db.all_annotations_for_book(ids[0])], ['u-2'])
        self.assertEqual(opened.count(bad_path), 1)
        self.assertEqual(res.skipped, {'Fixture Book': {ax.NO_QUOTE: 1}})    # still named in every run
        # a new edit of it in the app: tried again
        write(dict(bad, timestamp='2026-12-10T12:00:00.000Z'))
        ax.export_annotations(self.db, self.lib, open_book=counting)
        self.assertEqual(opened.count(bad_path), 2)

    def test_a_book_that_cannot_be_opened_is_named_not_reopened_and_its_removals_still_go(self):
        a = app_highlight(self.CH1, 'bright cold day', uuid='u-1', spine_name='ch1.xhtml')
        self.write([a])
        ax.export_annotations(self.db, self.lib)
        self.assertEqual([x['uuid'] for x in self.live()], ['u-1'])
        opened = []

        def locked(path, log=None):              # a DRM-locked EPUB, say
            opened.append(path)
            raise ValueError('locked')
        b = app_highlight(self.CH1, 'chin nuzzled', uuid='u-2', spine_name='ch1.xhtml')
        self.write([a, b])
        for _ in range(2):
            res = ax.export_annotations(self.db, self.lib, open_book=locked)
            self.assertEqual(len(res.notes), 1)
            self.assertIn('could not be opened', res.notes[0])
        self.assertEqual(len(opened), 1)
        tomb = {'uuid': 'u-1', 'type': 'highlight', 'timestamp': '2026-12-10T11:00:00.000Z', 'removed': True}
        self.write([tomb, b])
        res = ax.export_annotations(self.db, self.lib, open_book=locked)
        self.assertEqual(res.removed, 1)
        self.assertEqual(self.live(), [])
        self.assertEqual(len(opened), 1)

    def test_a_run_places_at_most_max_books(self):
        a = app_highlight(self.CH1, 'bright cold day', uuid='u-1', spine_name='ch1.xhtml')
        self.write([a])
        res = ax.export_annotations(self.db, self.lib, max_books=0)
        self.assertTrue(res.more)
        self.assertEqual(self.rows(), [])


if __name__ == '__main__':
    unittest.main()

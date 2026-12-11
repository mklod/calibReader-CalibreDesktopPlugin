# Last modified: 2026-12-10--2144
#
# annotations_export.py — CalibReader's highlights and notes into calibre's viewer (1.8.0).
#
# The app (1.0.9 and later) keeps the highlights and notes of a library's books in
# CalibReader_annotations.json at the library root, next to the other sidecars:
#
#   {"schema": 1, "updated_at": "...",
#    "books": {"<calibre uuid>": [
#        {"uuid": "...", "type": "highlight", "timestamp": "2026-11-28T17:40:12.345Z",
#         "spine_index": 3, "spine_name": "OEBPS/ch03.xhtml", "cr_start": 120, "cr_end": 164,
#         "highlighted_text": "...", "cr_before": "...", "cr_after": "...", "notes": "...",
#         "style": {"type": "builtin", "kind": "color", "which": "yellow"}, "cr_created": "..."},
#        {"uuid": "...", "type": "highlight", "timestamp": "...", "removed": true}, ...]}}
#
# This module brings them into calibre ONE WAY (app -> calibre): each live highlight
# becomes a calibre viewer highlight (start_cfi / end_cfi computed here), each app
# tombstone removes the copy calibre holds, and everything goes through calibre's own
# Cache.merge_annotations_for_book (user type "local", user "viewer": what calibre's
# E-book viewer and Browse annotations read). Nothing here writes metadata.db itself
# and nothing is ever written back to the app's file.
#
# Merge = calibre's: per highlight uuid, the newer timestamp wins (compared as calibre
# compares them, as strings). So a second sync adds nothing (same uuid, same
# timestamp), an edit made in the app later replaces calibre's copy, an edit or a
# delete made in calibre later is kept, and a delete in the app (a newer tombstone)
# removes the highlight from calibre on the next sync.
#
# WHERE A HIGHLIGHT GOES. The app anchors a highlight by a character count into the
# chapter's text as ITS web view sees it (cr_start / cr_end, UTF-16 units), plus the
# quote and 32 characters of context on each side. The app's page is not the file:
# among other things it collapses runs of blank "spacer" paragraphs (<p>&nbsp;</p>),
# which removes blank characters from its count. calibre's viewer shows the FILE (as
# calibre's own parser builds it). So each highlight is placed in the file's text, as
# calibre's viewer will build the page (calibre's extract_book + container + parser,
# the same calls the viewer's render_book makes), by:
#   1. the stored offsets, when the file's text there IS the quote and the context
#      around it matches; else
#   2. the quote found again (blank characters ignored on both sides: the only kind
#      the app removes), at the ONE place where the 32 characters before and after
#      also match; a quote that appears only once (12 or more letters) is taken there.
#   Anything else (the quote is not in the chapter, or two places fit equally well,
#   or the page is the one calibre replaces with its cover picture) is SKIPPED and
#   counted, never guessed.
# The CFIs follow calibre's viewer exactly (read_book/cfi.pyj encode): element steps
# 2, 4, 6..., [id] assertions for ids unique in the document, and a text offset
# counted (in UTF-16 units) over all the direct text children of the text's parent,
# on a path step that names the parent's first child.
#
# Copyright (C) 2026 CalibReader
# This program is free software: you can redistribute it and/or modify it under the terms of the GNU General
# Public License as published by the Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. It is distributed WITHOUT ANY WARRANTY; see the LICENSE file for details.

from __future__ import annotations

__license__   = 'GPL v3'
__copyright__ = '2026, CalibReader'

import copy
import json
import os
import re

ANNOTATIONS_FILE = 'CalibReader_annotations.json'
EXPORT_FORMAT = 'EPUB'
USER_TYPE, USER = 'local', 'viewer'
MAX_BOOKS_PER_RUN = 25          # books whose highlights need placing, per run; the rest follow
MIN_UNIQUE_LETTERS = 12         # a quote found once is taken there only if it is this long
BUILTIN_COLORS = ('yellow', 'green', 'blue', 'red', 'purple')

# Skip reasons (counted per book, shown in the summary).
NO_QUOTE = 'the highlighted text is not in the book'
AMBIGUOUS = 'the highlighted text appears in more than one place'
NO_CHAPTER = 'its chapter is not in the book'
COVER_PAGE = 'calibre shows that page as the cover picture'
NO_PLACE = 'no place in the page'


# -- text helpers (pure) -------------------------------------------------------------

_EXTRA_BLANKS = frozenset('\u00ad\u200b\u2060\ufeff\u180e')


def is_blank(c):
    '''Whitespace or an invisible blank. The app's spacer collapse removes only such
    characters, so the file's text and the app's text agree once they are dropped.'''
    return c.isspace() or c in _EXTRA_BLANKS


def strip_blanks(s):
    '''(s without blanks, index map: position in the result -> position in s).'''
    out, where = [], []
    for i, c in enumerate(s):
        if not is_blank(c):
            out.append(c)
            where.append(i)
    return ''.join(out), where


def u16len(s):
    '''JavaScript string length (UTF-16 code units): a DOM text node's .length.'''
    return len(s.encode('utf-16-le')) // 2


def u16_to_index(s, units):
    '''The Python index in `s` at `units` UTF-16 code units, or None when `units`
    falls inside a surrogate pair or past the end.'''
    if units < 0:
        return None
    n = 0
    for i, c in enumerate(s):
        if n == units:
            return i
        n += 2 if ord(c) > 0xFFFF else 1
        if n > units:
            return None
    return len(s) if n == units else None


def locate(text, start_u16, end_u16, quote, before='', after=''):
    '''Where the app's highlight is in `text` (the chapter's text as calibre builds
    the page). Returns (start, end, how) with Python indices into `text`, the span
    trimmed of blanks at both ends, and how = 'offsets' | 'quote'; or
    (None, None, reason).'''
    rq, _ = strip_blanks(quote or '')
    if not rq:
        return None, None, NO_QUOTE
    rb, _ = strip_blanks(before or '')
    ra, _ = strip_blanks(after or '')
    rt, where = strip_blanks(text)

    def context(k):
        return (rt[:k].endswith(rb), rt[k + len(rq):].startswith(ra))

    # 1. the stored offsets, when the text there is the quote and its context fits
    s = u16_to_index(text, start_u16) if isinstance(start_u16, int) else None
    e = u16_to_index(text, end_u16) if isinstance(end_u16, int) else None
    if s is not None and e is not None and s < e and text[s:e] == quote:
        rs, _ = strip_blanks(text[:s])
        k = len(rs)
        if rt[k:k + len(rq)] == rq and all(context(k)):
            return where[k], where[k + len(rq) - 1] + 1, 'offsets'

    # 2. the quote again, blanks ignored, at the one place its context fits
    hits = []
    k = rt.find(rq)
    while k >= 0:
        hits.append(k)
        k = rt.find(rq, k + 1)
    if not hits:
        return None, None, NO_QUOTE
    full = [k for k in hits if all(context(k))]
    if len(full) == 1:
        k = full[0]
    elif len(full) > 1:
        return None, None, AMBIGUOUS
    elif len(hits) == 1 and len(rq) >= MIN_UNIQUE_LETTERS:
        k = hits[0]
    elif len(hits) == 1 and any(context(hits[0])):
        k = hits[0]
    else:
        return None, None, AMBIGUOUS if len(hits) > 1 else NO_QUOTE
    return where[k], where[k + len(rq) - 1] + 1, 'quote'


# -- the page as calibre's viewer builds it (lxml) -------------------------------------

def _local(tag):
    return tag.rpartition('}')[2] if isinstance(tag, str) else None


def _is_element(node):
    return isinstance(node.tag, str)


class Page(object):
    '''One spine file as calibre's viewer turns it into a DOM (render_book.html_as_json
    + read_book/resources.pyj unserialize_html): <html> holds only <head> and <body>,
    comments are dropped (their tails stay), and <meta> / <base> children of <body>
    are dropped with their tails. `text` is the body's text in document order, as a
    TreeWalker(SHOW_TEXT) over the body sees it.'''

    def __init__(self, root):
        self.root = root
        self.body = None
        for child in root:
            if _is_element(child) and _local(child.tag) == 'body':
                self.body = child
                break
        self.ids = {}
        for el in root.iter():
            if _is_element(el):
                i = el.get('id')
                if i:
                    self.ids[i] = self.ids.get(i, 0) + 1
        self.segments = []          # (start, text, element, is_tail)
        parts = []
        pos = 0

        def add(el, is_tail, s):
            nonlocal pos
            self.segments.append((pos, s, el, is_tail))
            parts.append(s)
            pos += len(s)

        def rec(el):
            if el.text:
                add(el, False, el.text)
            for c in el:
                if _is_element(c):
                    if el is self.body and _local(c.tag) in ('meta', 'base'):
                        continue                    # not built by the viewer, tail included
                    rec(c)
                if c.tail:
                    add(c, True, c.tail)
        if self.body is not None:
            rec(self.body)
        self.text = ''.join(parts)
        self._order = None

    # -- element children as the viewer has them
    def element_children(self, parent):
        out = []
        for c in parent:
            if not _is_element(c):
                continue
            if parent is self.root and _local(c.tag) not in ('head', 'body'):
                continue
            if parent is self.body and _local(c.tag) in ('meta', 'base'):
                continue
            out.append(c)
        return out

    def direct_text(self, parent):
        '''[(text, owner, is_tail)] of `parent`'s direct text children, in order.'''
        out = []
        if parent.text:
            out.append((parent.text, parent, False))
        for c in parent:
            if _is_element(c) and parent is self.body and _local(c.tag) in ('meta', 'base'):
                continue
            if c.tail:
                out.append((c.tail, c, True))
        return out

    def _idspec(self, el):
        i = el.get('id')
        if i and self.ids.get(i) == 1:
            return '[' + re.sub(r'([\[\],^();~@!])', r'^\1', i) + ']'
        return ''

    def _path(self, el):
        steps = []
        node = el
        while node is not None:
            parent = node.getparent()
            if parent is None:
                steps.append('/2' + self._idspec(node))     # the root element under the document
                break
            kids = self.element_children(parent)
            steps.append('/{}{}'.format(2 * (kids.index(node) + 1), self._idspec(node)))
            node = parent
        return ''.join(reversed(steps))

    def segment_at(self, pos, is_end):
        '''(segment index, offset in it) of the character at `pos` (start) or just
        before `pos` (end).'''
        target = pos - 1 if is_end else pos
        lo, hi = 0, len(self.segments) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            start, s, _, _ = self.segments[mid]
            if target < start:
                hi = mid - 1
            elif target >= start + len(s):
                lo = mid + 1
            else:
                return mid, pos - start
        return None, None

    def cfi(self, pos, is_end=False):
        '''calibre's CFI (relative to the spine item) of a boundary in `text`: the start
        of the character at `pos`, or (is_end) the end of the character before it.'''
        i, off = self.segment_at(pos, is_end)
        if i is None:
            return None
        _, s, owner, is_tail = self.segments[i]
        parent = owner.getparent() if is_tail else owner
        offset = 0
        for t, o, tail in self.direct_text(parent):
            if o is owner and tail == is_tail:
                break
            offset += u16len(t)
        if not is_end and off == 0 and offset > 0:
            # The start of a text node that follows an element (`and` in `<em>Salt Year,
            # </em>and`): calibre decodes an offset on a text-node boundary to the END of
            # the earlier node (cfi.pyj node_for_text_offset: offset <= length), which is
            # BEFORE the element, so the element's words would join the highlight. The
            # same text position as the end of the text just before it is unambiguous.
            return self.cfi(pos, is_end=True)
        offset += u16len(s[:off])
        # The step names the parent's first child as the viewer has it: a text node (1)
        # or an element (2, with its id assertion). A dropped comment's tail is a text
        # node; a dropped <meta> / <base> under <body> takes its tail with it.
        step = '/1'
        if not parent.text:
            for c in parent:
                if _is_element(c):
                    if parent is self.body and _local(c.tag) in ('meta', 'base'):
                        continue
                    step = '/2' + self._idspec(c)
                    break
                if c.tail:
                    break
        return self._path(parent) + step + ':{}'.format(offset)

    def order(self):
        if self._order is None:
            self._order = {id(el): n for n, el in enumerate(self.root.iter())}
        return self._order

    def element_order_at(self, pos):
        i, _ = self.segment_at(pos, False)
        if i is None:
            return 0
        _, _, owner, is_tail = self.segments[i]
        return self.order().get(id(owner), 0)

    def order_of_id(self, frag):
        if not frag:
            return -1
        for el in self.root.iter():
            if _is_element(el) and el.get('id') == frag:
                return self.order().get(id(el), -1)
        return -1


# -- the book as calibre's viewer opens it ---------------------------------------------

class Book(object):
    '''An EPUB opened the way calibre's viewer opens it (srv/render_book.render):
    extract_book (the EPUB input plugin, for_viewer) into a temporary folder and
    render_book's SimpleContainer over it. Use as a context manager.'''

    def __init__(self, path, log=None):
        self.path = path
        self.log = log
        self._tdir = None
        self.container = None
        self.spine = []
        self.cover_page = None
        self._pages = {}
        self._toc = None

    def __enter__(self):
        from calibre.ebooks.oeb.iterator.book import extract_book
        from calibre.ptempfile import PersistentTemporaryDirectory
        from calibre.srv.render_book import SimpleContainer, find_epub_cover
        from calibre.utils.logging import DevNull
        log = self.log or DevNull()
        self._tdir = PersistentTemporaryDirectory('_cr_annots')
        _, opfpath, _ = extract_book(self.path, self._tdir, log=log)
        self.container = SimpleContainer(self._tdir, opfpath, log)
        self.spine = [name for name, _linear in self.container.spine_names]
        try:
            titlepage, raster = find_epub_cover(self.container)
            self.cover_page = titlepage if (titlepage and raster) else None
        except Exception:
            self.cover_page = None
        return self

    def __exit__(self, *a):
        import shutil
        if self._tdir:
            shutil.rmtree(self._tdir, ignore_errors=True)
        return False

    def opf_order(self):
        '''Spine items in OPF order, existing HTML only: how the app numbers chapters
        (its SpineParser keeps linear="no" items in place; calibre moves them last).'''
        from calibre.ebooks.oeb.base import OEB_DOCS
        out = []
        id_map = self.container.manifest_id_map
        for item in self.container.opf_xpath('//opf:spine/opf:itemref[@idref]'):
            name = id_map.get(item.get('idref'))
            if name and self.container.has_name(name) and self.container.mime_map.get(name, '').lower() in OEB_DOCS:
                out.append(name)
        return out

    def page(self, name):
        if name not in self._pages:
            from calibre.srv.render_book import ensure_body
            root = copy.deepcopy(self.container.parsed(name))
            ensure_body(root)
            self._pages[name] = Page(root)
        return self._pages[name]

    def toc_entries(self):
        '''[(spine index, element order of the destination, [titles from the top])],
        from calibre's own table of contents (as the viewer's: get_toc, else h1-h3).'''
        if self._toc is not None:
            return self._toc
        out = []
        try:
            from calibre.ebooks.oeb.polish.toc import from_xpaths, get_toc
            toc = get_toc(self.container, verify_destinations=False)
            if not len(toc):
                toc = from_xpaths(self.container, ['//h:h1', '//h:h2', '//h:h3'])

            def walk(node, family):
                for child in node:
                    titles = family + [child.title] if child.title else family
                    if child.dest in self.spine and child.title:
                        try:
                            where = self.page(child.dest).order_of_id(child.frag)
                        except Exception:
                            where = -1
                        out.append((self.spine.index(child.dest), where, titles))
                    walk(child, titles)
            walk(toc, [])
        except Exception:
            out = []
        self._toc = out
        return out

    def toc_family(self, spine_index, element_order):
        best = None
        for idx, where, titles in self.toc_entries():
            key = (idx, where)
            if key <= (spine_index, element_order) and (best is None or key >= best[0]):
                best = (key, titles)
        return list(best[1]) if best else []


def place(book, item):
    '''The calibre highlight for one live app highlight, or (None, reason).'''
    name = item.get('spine_name')
    if not (isinstance(name, str) and name in book.spine):
        idx = item.get('spine_index')
        order = book.opf_order()
        name = order[idx] if (isinstance(idx, int) and 0 <= idx < len(order)) else None
        if name not in book.spine:
            return None, NO_CHAPTER
    if name == book.cover_page:
        return None, COVER_PAGE
    page = book.page(name)
    s, e, how = locate(page.text, item.get('cr_start'), item.get('cr_end'), item.get('highlighted_text'),
                       item.get('cr_before') or '', item.get('cr_after') or '')
    if s is None:
        return None, how
    start_cfi, end_cfi = page.cfi(s), page.cfi(e, is_end=True)
    if not start_cfi or not end_cfi:
        return None, NO_PLACE
    spine_index = book.spine.index(name)
    annot = {
        'type': 'highlight',
        'uuid': item['uuid'],
        'timestamp': item['timestamp'],
        'highlighted_text': (item.get('highlighted_text') or '').strip(),
        'start_cfi': start_cfi,
        'end_cfi': end_cfi,
        'spine_name': name,
        'spine_index': spine_index,
        'style': clean_style(item.get('style')),
    }
    notes = item.get('notes')
    if isinstance(notes, str) and notes.strip():
        annot['notes'] = notes
    family = book.toc_family(spine_index, page.element_order_at(s))
    if family:
        annot['toc_family_titles'] = family
    return annot, how


def clean_style(style):
    if (isinstance(style, dict) and style.get('type') == 'builtin' and style.get('kind') == 'color'
            and style.get('which') in BUILTIN_COLORS):
        return {'type': 'builtin', 'kind': 'color', 'which': style['which']}
    return {'type': 'builtin', 'kind': 'color', 'which': 'yellow'}


# -- the app's file (pure) ------------------------------------------------------------

def load_annotations(library_path):
    '''(books dict, error). (None, None) when the file is absent.'''
    path = os.path.join(library_path, ANNOTATIONS_FILE)
    if not os.path.exists(path):
        return None, None
    try:
        with open(path, 'rb') as f:
            data = json.loads(f.read().decode('utf-8'))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return None, '{} could not be read ({}); highlights were not synced.'.format(ANNOTATIONS_FILE, exc)
    books = data.get('books') if isinstance(data, dict) else None
    if not isinstance(books, dict):
        return None, '{} has no "books"; highlights were not synced.'.format(ANNOTATIONS_FILE)
    return books, None


def _valid_stamp(ts):
    if not isinstance(ts, str) or not ts:
        return False
    try:
        from calibre.utils.iso8601 import parse_iso8601
    except ImportError:             # outside calibre (tests): the fixed form the app writes
        return re.match(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:?\d\d)$', ts) is not None
    try:
        parse_iso8601(ts, assume_utc=True)
        return True
    except Exception:
        return False


def app_highlights(entries):
    '''The app's highlight entries (live and removed) with a uuid and a readable stamp.
    Bookmarks stay in the app (they are not exported).'''
    out = []
    for e in entries if isinstance(entries, list) else ():
        if not isinstance(e, dict) or (e.get('type') or 'highlight') != 'highlight':
            continue
        if not isinstance(e.get('uuid'), str) or not e['uuid'] or not _valid_stamp(e.get('timestamp')):
            continue
        out.append(e)
    return out


def _stamp_key(x):
    # calibre's own comparison (db/annotations.safe_timestamp_sort_key): as strings
    ts = x.get('timestamp')
    return ts if isinstance(ts, str) else str(ts)


def plan_book(existing, items):
    '''Which app entries calibre does not have yet. `existing` = calibre's
    annotations_map_for_book. Returns (live entries to place, tombstones to send).'''
    held = {h.get('uuid'): h for h in (existing or {}).get('highlight', ()) if isinstance(h, dict)}
    live, gone = [], []
    for it in items:
        cur = held.get(it['uuid'])
        if cur is not None and not (it['timestamp'] > _stamp_key(cur)):
            continue                            # calibre holds this version, or a newer one
        if it.get('removed'):
            if cur is None or cur.get('removed'):
                continue                        # never exported, or already gone
            gone.append({'type': 'highlight', 'uuid': it['uuid'], 'timestamp': it['timestamp'], 'removed': True})
        else:
            live.append(it)
    return live, gone


# -- one run ---------------------------------------------------------------------------

# Highlights that could not be placed, for this calibre session: (library, book_id) ->
# {'stamp': the EPUB's (size, mtime), 'items': {uuid: (timestamp, reason)}, 'note': a could-not-open
# note or None}. Such a highlight stays "to do" against calibre, so without this every automatic
# sync (it runs whenever the app's files change) re-extracted its book on calibre's GUI thread, and
# books holding only such highlights filled every run's MAX_BOOKS_PER_RUN, so the books after them
# never synced. They are tried again after a new edit in the app, a changed EPUB, or a restart.
_UNPLACED = {}


def _format_stamp(db, book_id):
    try:
        st = os.stat(db.format_abspath(book_id, EXPORT_FORMAT))
        return (st.st_size, st.st_mtime_ns)
    except Exception:
        return None


class ExportResult(object):
    def __init__(self):
        self.found_file = False
        self.added = 0          # new or changed highlights written into calibre
        self.removed = 0        # highlights removed in calibre (deleted in the app)
        self.books = 0          # books whose highlights changed in calibre
        self.skipped = {}       # book title -> {reason: count}
        self.more = False       # books left for the next run (MAX_BOOKS_PER_RUN)
        self.notes = []
        self.placed_by_quote = 0

    def lines(self):
        out = []
        if self.added or self.removed:
            parts = []
            if self.added:
                parts.append('{} added or updated'.format(self.added))
            if self.removed:
                parts.append('{} removed'.format(self.removed))
            out.append('Highlights and notes (calibre\'s viewer): {}, in {} book(s).'.format(
                ', '.join(parts), self.books))
        for title, reasons in sorted(self.skipped.items()):
            why = '; '.join('{} ({})'.format(r, n) for r, n in sorted(reasons.items()))
            out.append('Highlights not placed in "{}": {}. They stay in the app.'.format(title, why))
        if self.more:
            out.append('More books\' highlights follow on the next sync.')
        return out


def export_annotations(db, library_path, log=None, max_books=MAX_BOOKS_PER_RUN, open_book=None):
    '''Merge the app's highlights into calibre (db = calibre's Cache API). Returns an
    ExportResult. Never raises for one book: a book that fails is skipped with a note.'''
    res = ExportResult()
    books, err = load_annotations(library_path)
    res.found_file = books is not None or err is not None
    if err:
        res.notes.append(err)
    if not books:
        return res
    open_book = open_book or Book
    by_uuid = {}
    for book_id in db.all_book_ids():
        u = db.field_for('uuid', book_id)
        if u:
            by_uuid[u.lower()] = book_id
    worked = 0
    for key in sorted(books):
        items = app_highlights(books[key])
        book_id = by_uuid.get(key.lower()) if isinstance(key, str) else None
        if not items or book_id is None:
            continue
        if not db.has_format(book_id, EXPORT_FORMAT):
            continue
        existing = db.annotations_map_for_book(book_id, EXPORT_FORMAT, user_type=USER_TYPE, user=USER)
        live, gone = plan_book(existing, items)
        if not live and not gone:
            continue
        title = db.field_for('title', book_id) or key
        stamp = _format_stamp(db, book_id)
        memo = _UNPLACED.get((library_path, book_id))
        if memo is None or stamp is None or memo['stamp'] != stamp:
            memo = {'stamp': stamp, 'items': {}, 'note': None}
        known = {it['uuid']: memo['items'][it['uuid']] for it in live
                 if memo['items'].get(it['uuid'], (None,))[0] == it['timestamp']}
        if memo['note'] and len(known) < len(live):
            known = {}                          # could not be opened, but there is something new: try again
        todo = [it for it in live if it['uuid'] not in known]
        if known:                               # named again in this run's summary, not tried again
            if memo['note']:
                res.notes.append(memo['note'])
            else:
                for _, how in known.values():
                    res.skipped.setdefault(title, {})
                    res.skipped[title][how] = res.skipped[title].get(how, 0) + 1
        if not todo and not gone:
            continue
        if worked >= max_books:
            res.more = True
            break
        worked += 1
        placed, unplaced, note = [], dict(known), memo['note'] if known else None
        if todo:
            try:
                path = db.format_abspath(book_id, EXPORT_FORMAT)
                with open_book(path, log) as book:
                    for it in todo:
                        try:
                            annot, how = place(book, it)
                        except Exception as exc:
                            annot, how = None, '{}: {}'.format(NO_PLACE, exc.__class__.__name__)
                        if annot is None:
                            res.skipped.setdefault(title, {})
                            res.skipped[title][how] = res.skipped[title].get(how, 0) + 1
                            unplaced[it['uuid']] = (it['timestamp'], how)
                        else:
                            placed.append(annot)
                            if how == 'quote':
                                res.placed_by_quote += 1
            except Exception as exc:
                note = 'Highlights in "{}" were not synced: the book could not be opened ({}).'.format(title, exc)
                res.notes.append(note)
                placed = []
                unplaced = {it['uuid']: (it['timestamp'], None) for it in live}
        if unplaced and stamp is not None:
            _UNPLACED[(library_path, book_id)] = {'stamp': stamp, 'items': unplaced, 'note': note}
        else:
            _UNPLACED.pop((library_path, book_id), None)
        if note and not placed and not gone:
            continue
        batch = placed + gone
        if not batch:
            continue
        before = copy.deepcopy(existing)
        db.merge_annotations_for_book(book_id, EXPORT_FORMAT, batch, user_type=USER_TYPE, user=USER)
        after = db.annotations_map_for_book(book_id, EXPORT_FORMAT, user_type=USER_TYPE, user=USER)
        if after != before:
            res.books += 1
            res.added += len(placed)
            res.removed += len(gone)
    return res

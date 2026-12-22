# KOBOPAGE e2e: a throwaway calibre library with two copies of the SAFE Metamorphosis:
# book 1 = EPUB + KEPUB (kepubify 4.0.4 output, the plugin fixture), book 2 = EPUB only.
import os, sys
from calibre.db.legacy import LibraryDatabase
from calibre.ebooks.metadata.meta import get_metadata
library, epub, kepub = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(library, exist_ok=True)
db = LibraryDatabase(library)
try:
    api = db.new_api
    for i in (1, 2):
        with open(epub, 'rb') as f:
            mi = get_metadata(f, 'epub')
        mi.title = 'Metamorphosis KEPUB' if i == 1 else 'Metamorphosis plain'
        ids, dups = api.add_books([(mi, {'EPUB': epub})])
        if i == 1:
            api.add_format(ids[0], 'KEPUB', kepub)
    for book_id in sorted(api.all_book_ids()):
        print('BOOK', book_id, api.field_for('title', book_id), api.field_for('uuid', book_id), api.formats(book_id))
finally:
    db.close()

KOBOPAGE (CalibReader 1.1.0) e2e, run on the M6, Dec 10 2026. Not shipped.

e2e.sh <plugin sha> <tag>: a throwaway calibre library (the SAFE Metamorphosis twice: with a
KEPUB, and EPUB only; make_lib2.py), Calibre-Web 0.6.27 on 127.0.0.1:18383 with its own app.db
(cw-run.py: the venv's python 3.9 has no hashlib.scrypt), a simulated Kobo (../kobo_sim.py), the
plugin's CLI push of a reader place (chapter 3, textAnchor 24125), then what the Kobo receives on
its next sync. Calibre-Web is stopped by its PID. Paths: ~/builds/kobopage (venv: cw-venv).
Results: 4f892db sends the plain EPUB the reader's own word (4 characters before it); the fix
sends the word 1,003 characters before it (PP 44.9385, CSPP 57.5058, no Location); the KEPUB
book gets kobo.21.6 in both.

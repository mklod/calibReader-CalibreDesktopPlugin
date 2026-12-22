#!/bin/zsh
# KOBOPAGE e2e on the M6: Calibre-Web 0.6.27 (127.0.0.1:18383, own app.db, stopped by its PID),
# a simulated Kobo, the plugin's CLI push at plugin sha $1 (tag $2). Prints what the Kobo receives.
SHA=$1; TAG=$2
K=~/builds/kobopage
E=$K/e2e-$TAG
PORT=18383
CW="http://127.0.0.1:$PORT"
BIN=~/Applications/calibre.app/Contents/MacOS
PY=/opt/homebrew/bin/python3
P=$K/plugin-$TAG
/usr/bin/python3 -c "import shutil,sys; shutil.rmtree(sys.argv[1], ignore_errors=True)" $E
mkdir -p $E/cw $E/kobo $E/cfg
echo "load at start: `uptime`"
git -C $K/plugin worktree add -q --detach $P $SHA 2>/dev/null || git -C $P checkout -q --detach $SHA
echo "plugin at `git -C $P rev-parse --short HEAD`"
CALIBRE_CONFIG_DIRECTORY=$E/cfg $BIN/calibre-debug -e $K/make_lib2.py -- $E/library $P/tests/fixtures/metamorphosis.epub $P/tests/fixtures/metamorphosis.kepub > $E/make_lib.log 2>&1
grep BOOK $E/make_lib.log
# Calibre-Web, first start on $PORT (CALIBRE_PORT: the default port of a new settings row), to make app.db
export CALIBRE_PORT=$PORT
CALIBRE_DBPATH=$E/cw $K/cw-venv/bin/python3 $K/cw-run.py -p $E/cw/app.db -i 127.0.0.1 -o $E/cw/calibre-web.log > $E/cw/stdout1.log 2>&1 &
CWPID=$!
echo $CWPID > $E/cw/pid
for i in {1..60}; do curl -s -o /dev/null -m 2 $CW/ && break; sleep 1; done
curl -s -o /dev/null -w "first start answers %{http_code}\n" -m 3 $CW/
kill $CWPID; sleep 3
ps -p $CWPID > /dev/null && echo "first start still running" || echo "first start PID $CWPID stopped (app.db made)"
$PY $P/tests/e2e/cw_setup.py --app-db $E/cw/app.db --library $E/library --kepubify '' --token-file $E/cw/token.txt
sqlite3 $E/cw/app.db "UPDATE settings SET config_port=$PORT;"
CALIBRE_DBPATH=$E/cw $K/cw-venv/bin/python3 $K/cw-run.py -p $E/cw/app.db -i 127.0.0.1 -o $E/cw/calibre-web.log > $E/cw/stdout2.log 2>&1 &
CWPID=$!
echo $CWPID > $E/cw/pid
echo "Calibre-Web PID $CWPID"
for i in {1..60}; do curl -s -o /dev/null -m 2 $CW/ && break; sleep 1; done
curl -s -o /dev/null -w "Calibre-Web answers %{http_code}\n" -m 3 $CW/
KS="$PY $P/tests/e2e/kobo_sim.py --cw $CW --token-file $E/cw/token.txt --state $E/kobo"
$=KS init
echo "--- Kobo first sync"
$=KS sync
U1=`sqlite3 $E/library/metadata.db "select uuid from books where title='Metamorphosis KEPUB'"`
U2=`sqlite3 $E/library/metadata.db "select uuid from books where title='Metamorphosis plain'"`
echo "KEPUB book $U1 / plain book $U2"
CH2=OEBPS/7446794606207039498_5200-h-1.htm.xhtml
# The Kobo's own place: early in Part II (the app will be further on)
$=KS put $U1 KoboSpan kobo.3.1 $CH2 30.0 3.0
$=KS put $U2 '' '' $CH2 30.0 3.0
$=KS sync > /dev/null
sleep 2
# The app's place: Part II (chapter 3), textAnchor 24125, written after the Kobo's place
$PY - $E/library $U1 $U2 <<'PYEOF'
import json, sys, datetime, os
lib, u1, u2 = sys.argv[1:4]
t = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.') + '000Z'
e = {'chapter': 3, 'page': 12, 'scrollY': 0, 'progress': 0.45, 'textAnchor': 24125, 'updated_at': t,
     'deviceId': '2CC5EEC4-D75D-4592-803C-F1CA6D74D508'}
json.dump({'schema': 1, 'positions': {u1: dict(e), u2: dict(e)}}, open(os.path.join(lib, 'CalibReader_positions.json'), 'w'))
print('app place written', t)
PYEOF
echo "--- plugin push (CLI, --push)"
SINCE=`date -u -v-1H +%Y-%m-%dT%H:%M:%S.000Z`
(cd $P && $PY kobo_import.py --library $E/library --app-db $E/cw/app.db --push --calibre-web $CW --state $E/push-state.json --since $SINCE 2>&1) | sed 's/[0-9a-f]\{32\}/<token>/g'
echo "--- Kobo sync after the push: what the Kobo receives"
$=KS sync
echo "--- GET state (raw, as the Kobo asks for one book)"
$=KS get $U1
$=KS get $U2
echo "--- what each place names in the book's text"
(cd $P && $PY - $P/tests/fixtures/metamorphosis.epub <<'PYEOF'
import sys
import kobo_position as k
e = k.Book(sys.argv[1]); kp = k.Book(sys.argv[1].replace('.epub', '.kepub'))
ct = e.text(3)
print('reader first words (textAnchor 24125):', repr(ct.excerpt(24125, 50)))
for name, book in (('KEPUB', kp), ('plain', None)):
    loc = k.kobo_location(e, 3, 24125, book)
    print(name, 'sent:', {x: loc[x] for x in ('type', 'value', 'progressPercent', 'contentSourceProgressPercent', 'anchor')},
          'names:', repr(ct.excerpt(loc['anchor'], 50)), 'chars before the reader:', 24125 - loc['anchor'])
PYEOF
)
kill $CWPID; sleep 2
ps -p $CWPID > /dev/null && echo "Calibre-Web still running" || echo "Calibre-Web PID $CWPID stopped"
git -C $K/plugin worktree remove --force $P
echo "load at end: `uptime`"
echo E2E-DONE

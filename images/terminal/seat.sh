#!/bin/bash
# The seat's one process: ttyd, a terminal in the browser, serving a tmux
# session that outlives the page. A reload, a closed tab or a dropped
# connection attaches to the same session, so nothing a student had open is
# lost; two tabs show the same screen. The password is the seat's, from the
# desk's seats.csv, and reaches ttyd as basic auth: the proxy adds it once the
# desk's cookie is there, so from a classmate's seat this terminal asks for a
# password nobody has. The browser tab says SEAT_TITLE, the seats.yml's title
# that `up` passes, and "Exam seat" without it.
set -eu
: "${SEAT_PASSWORD:?no SEAT_PASSWORD}"
exec ttyd --writable --port 7681 --credential "student:${SEAT_PASSWORD}" \
    --client-option fontSize=15 \
    --client-option titleFixed="${SEAT_TITLE:-Exam seat}" \
    tmux new-session -A -s main -c /home/student/project

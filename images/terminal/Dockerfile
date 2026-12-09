# One student's exam seat as a terminal in the browser: ttyd
# serving a tmux session with bash, and the lab's tools in the lab's versions.
# Debian 13 is what the lab runs, so gcc is 14.2, nano 8.4, make 4.4,
# tmux 3.5 and entr 5.7, the same as at a lab seat. No editor but nano, no
# network at run time. Written 2026-10-21; README.md beside this says how a
# student runs the checks and why this is not the VS Code seat in images/c.
FROM debian:trixie-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       gcc libc6-dev make nano entr tmux ncurses-term less procps \
    && rm -rf /var/lib/apt/lists/* \
    && gcc --version | head -n 1 && nano --version | head -n 1 && tmux -V && make --version | head -n 1

# ttyd, the terminal in the browser: not in Debian 13, so the release's static
# binary, pinned by the checksum in that release's SHA256SUMS.
ADD --checksum=sha256:8a217c968aba172e0dbf3f34447218dc015bc4d5e59bf51db2f2cd12b7be4f55 \
    https://github.com/tsl0922/ttyd/releases/download/1.7.7/ttyd.x86_64 /usr/local/bin/ttyd
RUN chmod 755 /usr/local/bin/ttyd && ttyd --version

# The student, by the host's uid and gid (exam.py build passes them), so that
# the seat's files on the host are the host user's: the host is what snapshots
# and pushes them. A gid the base image already has is reused by number.
ARG UID=1000
ARG GID=1000
RUN (getent group "$GID" >/dev/null || groupadd -g "$GID" student) \
    && useradd -m -u "$UID" -g "$GID" -s /bin/bash student \
    && mkdir -p /home/student/project /home/student/.local/share/nano
COPY nanorc /home/student/.nanorc
COPY tmux.conf /home/student/.tmux.conf
COPY bashrc /home/student/.bashrc
RUN chown -R "$UID:$GID" /home/student
COPY seat.sh /usr/local/bin/seat.sh

USER student
WORKDIR /home/student/project
ENV LANG=C.UTF-8 TERM=xterm-256color
EXPOSE 7681
CMD ["/usr/local/bin/seat.sh"]

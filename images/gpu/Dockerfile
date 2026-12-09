# One student's seat for CUDA homework: the terminal seat of
# images/terminal (ttyd serving a tmux session; gcc 14.2, make, nano, entr and
# tmux in the lab's versions, Debian 13 being what the lab runs) with
# Debian's CUDA toolkit, nvcc 12.4, the same toolkit and the same defaults the
# lab gets. The GPU and its driver are the host's: `up` gives a seat whose
# seat.json says "gpu": true the device through CDI (--device
# nvidia.com/gpu=all), which mounts the host's driver libraries and nvidia-smi
# into the container at every start. Written 2026-10-22; README.md beside this
# says why, and the files it copies are the terminal image's own.
FROM debian:trixie-slim

# contrib and non-free, where Debian keeps the CUDA toolkit.
RUN sed -i 's/^Components: main$/Components: main contrib non-free non-free-firmware/' \
        /etc/apt/sources.list.d/debian.sources \
    && grep -q 'non-free' /etc/apt/sources.list.d/debian.sources

# The terminal seat's tools, then the toolkit. Without recommends: no Nsight,
# no cuda-gdb, no documentation. nvcc wants a g++ no newer than 13 and pulls
# g++-13 for itself; gcc and g++ stay 14.2, the lab's.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       gcc libc6-dev make nano entr tmux ncurses-term less procps \
       nvidia-cuda-toolkit \
    && rm -rf /var/lib/apt/lists/* \
    && gcc --version | head -n 1 && nano --version | head -n 1 && tmux -V && make --version | head -n 1 \
    && nvcc --version | tail -n 2

# ttyd, the terminal in the browser: not in Debian 13, so the release's static
# binary, pinned by the checksum in that release's SHA256SUMS.
ADD --checksum=sha256:8a217c968aba172e0dbf3f34447218dc015bc4d5e59bf51db2f2cd12b7be4f55 \
    https://github.com/tsl0922/ttyd/releases/download/1.7.7/ttyd.x86_64 /usr/local/bin/ttyd
RUN chmod 755 /usr/local/bin/ttyd && ttyd --version

# The student, by the host's uid and gid (exam.py build passes them), so that
# the seat's files on the host are the host user's: the host is what snapshots
# them. A gid the base image already has is reused by number.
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

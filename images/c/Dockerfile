# One student's C exam seat: VS Code in the browser (code-server) with gcc,
# gdb, make and clangd, and the clangd extension baked in. No network at run
# time and no extension gallery, so nothing inside can reach an AI. A first
# cut, 2026-10-08; README.md beside this says how a student runs
# the checks and why.
FROM codercom/code-server:latest

USER root
# The base is Debian 13, whose gcc is 14: the lab's is 14.2.
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev gdb make clangd \
    && rm -rf /var/lib/apt/lists/* \
    && gcc --version | head -n 1 && clangd --version | head -n 1

USER coder
# C language support from Open VSX: clangd, since Microsoft's C/C++ extension
# is not on Open VSX. The gallery is switched off at run time.
RUN code-server --install-extension llvm-vs-code-extensions.vscode-clangd \
    || echo "the extension did not install; the editor and the terminal still work"

# The seat's settings, settings.json: the Java image's, less the Java ones
# (images/java/Dockerfile says why each is there), with clangd pointed at the
# system's, so it never offers to download one, and the terminal drawn in the
# page instead of on a canvas, which is what lets check-seat.py read make's
# output.
COPY --chown=coder:coder settings.json /home/coder/.local/share/code-server/User/settings.json

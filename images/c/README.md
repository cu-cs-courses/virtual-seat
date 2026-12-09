# The C seat image

An editor seat for C: code-server on Debian 13 with gcc 14, gdb, make and
clangd from the distribution, and Open VSX's clangd extension, since
Microsoft's C/C++ extension is not on Open VSX. The settings are the Java
image's without the Java ones, plus the two below. There is no network inside
and no extension gallery.

## How a student runs the checks: a terminal and `make test`

A C exam's starter carries a `Makefile` whose `test` target builds the
program and runs its checks, `assert`s in `main` that stop at the first one
that fails and name its line. The student opens a terminal from the menu
(☰, *Terminal*, *New Terminal*) and types `make test`. The seat README says
so in those words.

Why a terminal and `make test` rather than clangd's build task:

- **It is what a C course does all term.** Students who build with `make` in
  a terminal meet nothing new in the exam.
- **It needs no shortcut.** The menu takes a click and the command takes
  typing; the build task's `Ctrl+Shift+B` is the kind of shortcut LockDown
  swallows, and it would need a `.vscode/tasks.json` in every starter that
  hides the command the course teaches.
- **The check can read it.** `terminal.integrated.gpuAcceleration` is off, so
  the terminal is drawn in the page rather than on a canvas, and
  `check-seat.py` reads `make test`'s output from it the way it reads Java's
  Debug Console.

The other setting, `clangd.path`, points the extension at the system's
clangd, so it never offers to download one. A starter's `compile_flags.txt`
holding `-Wall` makes clangd warn where `gcc -Wall` would.

## What `exam.py check` shows

The seat opens trusted, dark, README first, no chat panel; the exam's `.c`
file opens with `clangd: idle` in the status bar and no problems; a terminal
opens and `make test` compiles and stops at the first failing `assert`. A
seat is about 460 MB and 95 processes with clangd up.

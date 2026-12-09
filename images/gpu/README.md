# The GPU seat image

The terminal seat of `images/terminal` with the CUDA toolkit, for CUDA
homework: a student without a GPU of their own works in a seat on the host,
with the host's GPU behind it, from any browser.

## What is in it

Debian 13 with `contrib non-free non-free-firmware`, and
`nvidia-cuda-toolkit` 12.4 installed with `--no-install-recommends`. nvcc
wants a g++ no newer than 13, pulls `g++-13` and calls it from its own
directory (`/usr/lib/nvidia-cuda-toolkit/bin/g++`); `gcc` on the student's
path stays 14.2, and there is no `g++` there. A plain `nvcc -o prog prog.cu`
builds sm_52 code and compute_52 PTX, which the driver compiles for the GPU it
finds when the program first runs. Everything else is the terminal image's
own: `nanorc`, `tmux.conf`, `bashrc` and `seat.sh` here are links to
`../terminal/`, which `deploy` ships as the files they name, so they are
written once. The image is about 8 GB on disk, most of it the CUDA
libraries.

`seat.json` is the terminal one plus `"gpu": true`, which is what makes
`up` add `--device nvidia.com/gpu=all` to each seat's `docker run`.

## The driver comes from the host

The GPU reaches a seat through CDI only, never through Docker's runtime
configuration: NVIDIA's `nvidia-cdi-refresh` unit on the host (from the
NVIDIA container toolkit) writes `/var/run/cdi/nvidia.yaml`, and Docker reads
it at every container start, mounting the host's driver libraries,
`nvidia-smi` among them, and the `/dev/nvidia*` nodes. README section 9 says
what to do when that file is missing or stale.

The toolkit's `nvidia-cuda-dev` depends on a `libcuda1`, so Debian's own
driver libraries come into the image with it: `libcuda1`,
`libnvidia-ptxjitcompiler1`, `libnvidia-ml1`, `libnvidia-pkcs11-openssl3`,
behind Debian's alternatives links in `/usr/lib/x86_64-linux-gnu`. **They do
not shadow the host's, and so are kept**: at every start CDI's
`create-symlinks` hook points `libcuda.so.1`, `libnvidia-ptxjitcompiler.so.1`
and `libnvidia-ml.so.1` at the host's files, after a `docker restart` as
after a first start, and a program in a seat maps the host's `libcuda`. That
matters most for the PTX compiler, which must know the host's GPU. If a later
toolkit's hook ever stops replacing existing links, a program stops finding
the GPU; the fix is a `dpkg --purge --force-depends` of those four packages
in the Dockerfile.

## What a seat shows

- `nvidia-smi` in a seat shows the whole GPU's memory and load, but only that
  seat's own processes; `exam.py status` on the host shows every seat's.
- A CUDA process holds about 260 MiB of GPU memory before it allocates
  anything.
- A program that never calls `cudaFree` says nothing: the driver takes the
  memory back when it exits. A kernel that writes far past a `cudaMalloc`
  gets *an illegal memory access was encountered* from the next CUDA call,
  and that seat's process is done with the GPU; other seats carry on.
- `compute-sanitizer` ships in the toolkit; a GPU newer than the toolkit may
  not be supported by it.
- A seat is a few MB and four processes with tmux up, as the terminal seat
  is; `resources: { memory: 2000m, cpus: 2 }` leaves nvcc room.

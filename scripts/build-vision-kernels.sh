#!/bin/sh
# clang targeting wasm32 with wasm-ld, or ZIG=/path/to/zig (tested with 0.17.1).
set -eu
cd "$(dirname "$0")/.."
if [ -n "${ZIG:-}" ]; then
  set -- "$ZIG" cc -target wasm32-freestanding
else
  set -- clang --target=wasm32
fi
"$@" -O3 -msimd128 -ffreestanding -fno-builtin -nostdlib -Wl,--no-entry -Wl,--strip-all -Wl,--export-memory \
  scripts/vision-kernels.c -o miniprogram/utils/vision-kernels.wasm

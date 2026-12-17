#!/bin/sh
# Build skyserve/skyrender/skyjob when the sources are newer than the binary (a no-op otherwise). Needs rustup's cargo.
# Low priority, two jobs: the first build on an old laptop takes ~5 minutes and must not starve the board.
cd "$(dirname "$0")" || exit 1
export PATH="$HOME/.cargo/bin:$PATH"
command -v cargo >/dev/null 2>&1 || { echo "skyrender: no cargo; install rustup (user-level) to use LEVITY_SKY_BACKEND=wgpu" >&2; exit 1; }
BIN=target/release/skyserve
if [ -x "$BIN" ] && [ -z "$(find src Cargo.toml Cargo.lock ../../src/LevityDash/lib/ui/frontends/PySide/canvas/shaders/clouds.frag -newer "$BIN" -print -quit 2>/dev/null)" ]; then
	echo "skyrender: $BIN is up to date"; exit 0
fi
exec nice -n 15 cargo build --release -j2

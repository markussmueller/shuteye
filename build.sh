#!/bin/sh
# Build msm-front-light's two C programs into OUT (default ./build), plus the fake-controller test builds.
#   msm-front-light-read     unprivileged reader, compiled without the write function
#   msm-front-light-helper   the root helper (installed only by install-helper.sh, through the admin prompt)
#   test/read-fake, test/helper-fake   the same sources linked with fake_smc.c, for tests only
# No dependencies beyond the Xcode command line tools; every warning is an error. The build is deterministic:
# the same sources and toolchain give the same helper bytes in any folder. helper.sha256 holds the reference
# build and the compiler, linker and SDK it was made with; another toolchain gives other bytes.
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
out="${1:-$here/build}"
mkdir -p "$out/test"
# The SDK named: plain `xcrun clang` also searches /usr/local/include and /usr/local/lib, outside the SDK.
cc="/usr/bin/xcrun --sdk macosx clang"
flags="-std=c11 -O2 -Wall -Wextra -Wpedantic -Werror -mmacosx-version-min=26.0 -Wl,-dead_strip"
cd "$here"

$cc $flags -framework IOKit -o "$out/msm-front-light-read" read.c smc.c smc_text.c
$cc $flags -DMSM_SMC_WRITE -framework IOKit -o "$out/msm-front-light-helper" helper.c smc.c smc_text.c
$cc $flags -o "$out/test/read-fake" read.c fake_smc.c smc_text.c
$cc $flags -DMSM_SMC_WRITE -DMSM_FRONT_LIGHT_TEST -DIDLE_EXIT_MS=3000 -o "$out/test/helper-fake" helper.c fake_smc.c smc_text.c

# The reader must not contain the write path at all.
if nm "$out/msm-front-light-read" | grep -q smc_write; then
  echo "msm-front-light-read contains smc_write" >&2
  exit 1
fi
echo "built into $out"
echo "helper sha256 $(shasum -a 256 "$out/msm-front-light-helper" | awk '{print $1}')" \
  "(reference build: $(awk 'NR == 1 {print $1}' "$here/helper.sha256" 2>/dev/null || echo none))"

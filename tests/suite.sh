#!/bin/sh
# Called by run.sh inside the virtual machine; the tests run in parallel in separate processes.
[ "$VADER5_VM" = 1 ] || { echo "Use tests/run.sh instead"; exit 1; }
cd "$(dirname "$0")" || exit 1
export PYTHONPATH=.. PYTHONDONTWRITEBYTECODE=1 QT_QPA_PLATFORM=offscreen
logs=$(mktemp -d) && trap 'rm -r "$logs"' EXIT
tests=$(python3 - <<'P'
import glob, unittest
def names(suite):
    for t in suite:
        yield from names(t) if isinstance(t, unittest.TestSuite) else [t.id()]
print("\n".join(names(unittest.defaultTestLoader.loadTestsFromNames([f[:-3] for f in sorted(glob.glob("test_*.py"))]))))
P
)
count=$(echo "$tests" | wc -l)
if echo "$tests" | xargs -P 6 -I{} sh -c 'timeout 60 python3 -W ignore -m unittest "$1" >"$2/$1" 2>&1 || { echo "FAILED: $1"; cat "$2/$1"; exit 1; }' _ {} "$logs"
then echo "$count tests passed"; else exit 1; fi

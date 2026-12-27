#!/bin/sh
# Run only the disposable graph test. No home, project cache or host socket is mounted.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd -P)
: "${SYNC_TEST_CBM:?Set SYNC_TEST_CBM to the native Codebase Memory executable}"
test -x "$SYNC_TEST_CBM"
exec bwrap --unshare-all --die-with-parent --new-session \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
  --proc /proc --dev /dev --tmpfs /tmp --tmpfs /run --tmpfs /test \
  --ro-bind "$SYNC_TEST_CBM" /cbm --ro-bind "$root" /repo --chdir /repo \
  --clearenv --setenv HOME /test --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 \
  --setenv SYNC_TEST_CBM /cbm /usr/bin/python3 -IB -m unittest discover \
  -s plugins/hindsight-wrapper/tests -p test_project_sync.py -k test_real_graph_roundtrip -v

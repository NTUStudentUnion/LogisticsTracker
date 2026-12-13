#!/bin/sh
# A stand-in for deploy/gcp/smoke.sh, only for deploy/gcp/tests/release.test.sh. It records the address it
# was asked to test, and fails when FAKE_SMOKE_FAIL says so: "candidate" fails the test of a tag's address
# (one with --- in it), "live" fails the test of the service's own address.
#
# FAKE_SMOKE_SIGNAL (the same two words) makes the test of that address behave like a cancelled workflow run
# instead: it sends release.sh the signal named by FAKE_SIGNAL_NAME (TERM by default, or INT), then keeps
# running for 25 seconds, as a real smoke test waiting for a cold start would. If release.sh stops it, it
# writes smoke.terminated; if nothing does, it writes smoke.finished after the 25 seconds. So the test can
# tell a release.sh that stops its smoke test (and answers the signal at once) from one that waits for it.
set -eu

dir=${FAKE_GCLOUD_DIR:?FAKE_GCLOUD_DIR is not set}
echo "$1" >> "$dir/smoke.log"

case $1 in
  *---*) kind=candidate ;;
  *) kind=live ;;
esac
case ,${FAKE_SMOKE_SIGNAL:-}, in
  *,"$kind",*)
    sleep 25 &
    sleeper=$!
    trap 'echo terminated > "$dir/smoke.terminated"; kill "$sleeper" 2> /dev/null; exit 143' TERM
    kill -s "${FAKE_SIGNAL_NAME:-TERM}" "$PPID"
    wait "$sleeper"
    echo finished > "$dir/smoke.finished"
    exit 0
    ;;
esac
case ,${FAKE_SMOKE_FAIL:-}, in
  *,"$kind",*)
    echo "smoke: FAIL: (fake) the $kind check failed" >&2
    exit 1
    ;;
esac
echo "smoke: all 9 checks passed against $1 (fake)"

#!/bin/sh
# A stand-in for deploy/gcp/smoke.sh, only for deploy/gcp/tests/release.test.sh. It records the address it
# was asked to test, and fails when FAKE_SMOKE_FAIL says so: "candidate" fails the test of a tag's address
# (one with --- in it), "live" fails the test of the service's own address.
set -eu

dir=${FAKE_GCLOUD_DIR:?FAKE_GCLOUD_DIR is not set}
echo "$1" >> "$dir/smoke.log"

case $1 in
  *---*) kind=candidate ;;
  *) kind=live ;;
esac
case ,${FAKE_SMOKE_FAIL:-}, in
  *,"$kind",*)
    echo "smoke: FAIL: (fake) the $kind check failed" >&2
    exit 1
    ;;
esac
echo "smoke: all 9 checks passed against $1 (fake)"

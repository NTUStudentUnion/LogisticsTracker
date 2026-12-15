#!/bin/sh
# Tests the control flow of deploy/gcp/release.sh against a fake gcloud (deploy/gcp/tests/bin/gcloud) and a
# fake smoke test, so what the deploy workflow relies on is proved without Google Cloud:
#
#   migrate fails        => no new revision, nothing deployed
#   the revision fails   => traffic never moves
#   smoke fails          => traffic never moves
#   everything passes    => traffic moves, then the worker job is updated
#   and every failure after traffic moved puts it back, or says plainly that it could not,
#   and so does a cancelled run (SIGTERM, SIGINT) until the live check has passed, after which it does not.
#
#   sh deploy/gcp/tests/release.test.sh
#
# Needs sh and jq. Exit status 0 when every check passes, 1 otherwise.

set -u

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
release=$here/../release.sh
work=$(mktemp -d)
trap 'cd / && rm -rf "$work"' EXIT

PATH=$here/bin:$PATH
export PATH
GCP_PROJECT_ID=test-project
GCP_REGION=asia-southeast1
GCP_SERVICE=logistics-tracker
GCP_MIGRATE_JOB=logistics-tracker-migrate
GCP_WORKER_JOB=logistics-tracker-worker
GCP_CANDIDATE_TAG=candidate
RELEASE_SMOKE=$here/fake-smoke.sh
export GCP_PROJECT_ID GCP_REGION GCP_SERVICE GCP_MIGRATE_JOB GCP_WORKER_JOB GCP_CANDIDATE_TAG RELEASE_SMOKE

image=asia-southeast1-docker.pkg.dev/test-project/logistics-tracker/app:0123456789abcdef0123456789abcdef01234567
old=logistics-tracker-00001-abc
new=logistics-tracker-00002-fake
candidate_url=https://candidate---logistics-tracker-123456789012.asia-southeast1.run.app
live_url=https://logistics-tracker-123456789012.asia-southeast1.run.app

checks=0
failures=0
scenario_name=""
dir=""
rc=0

scenario() { # scenario NAME [follows-latest]: a fresh fake Cloud Run with one revision serving
  scenario_name=$1
  dir=$work/$(echo "$1" | tr -c 'A-Za-z0-9\n' '-')
  mkdir -p "$dir"
  FAKE_GCLOUD_DIR=$dir
  export FAKE_GCLOUD_DIR
  unset FAKE_FAIL FAKE_SMOKE_FAIL FAKE_SIGNAL FAKE_SMOKE_SIGNAL FAKE_SIGNAL_NAME GITHUB_ACTIONS
  GCP_WORKER_JOB=logistics-tracker-worker
  GCP_CANDIDATE_TAG=candidate
  export GCP_WORKER_JOB GCP_CANDIDATE_TAG
  follows_latest=false
  if [ "${2:-}" = follows-latest ]; then follows_latest=true; fi
  cat > "$dir/state.json" <<EOF
{"service":"$GCP_SERVICE","number":"123456789012","region":"$GCP_REGION","n":1,
 "latest":"$old","traffic":{"$old":100},"latest_flag":$follows_latest,"tags":{},"images":{},
 "original":"$old=100",
 "jobs":{"$GCP_MIGRATE_JOB":"hello","$GCP_WORKER_JOB":"hello"}}
EOF
  GITHUB_STEP_SUMMARY=$dir/summary.md
  GITHUB_OUTPUT=$dir/output.txt
  export GITHUB_STEP_SUMMARY GITHUB_OUTPUT
  : > "$GITHUB_STEP_SUMMARY"
  : > "$GITHUB_OUTPUT"
  : > "$dir/calls.log"
}

# run_release [NAME=VALUE]... [IMAGE]: run the script, after exporting each NAME=VALUE (a setting for
# this scenario only: scenario() puts them back). Not a prefix assignment, whose effect on a shell
# function differs between shells.
run_release() {
  while [ "$#" -gt 0 ]; do
    case $1 in
      [A-Z]*=*) export "${1?}"; shift ;;
      *) break ;;
    esac
  done
  rc=0
  started=$(date +%s)
  sh "$release" "$@" > "$dir/out" 2>&1 || rc=$?
  elapsed=$(($(date +%s) - started))
}

pass() {
  checks=$((checks + 1))
}

bad() {
  checks=$((checks + 1))
  failures=$((failures + 1))
  echo "FAIL [$scenario_name] $1" >&2
}

equal() { # equal DESCRIPTION ACTUAL EXPECTED
  if [ "$2" = "$3" ]; then pass; else bad "$1: expected '$3' but got '$2'"; fi
}

state() { # state JQ_EXPRESSION
  jq -c "$1" "$dir/state.json"
}

exit_status() {
  equal "exit status" "$rc" "$1"
}

called() { # called TEXT: some gcloud call contained TEXT
  if grep -q -F -- "$1" "$dir/calls.log"; then pass; else bad "gcloud was never called with: $1"; fi
}

not_called() {
  if grep -q -F -- "$1" "$dir/calls.log"; then bad "gcloud must not be called with: $1"; else pass; fi
}

call_count() { # call_count TEXT COUNT
  equal "number of calls with '$1'" "$(grep -c -F -- "$1" "$dir/calls.log" || true)" "$2"
}

line_of() {
  grep -n -F -- "$1" "$dir/calls.log" | head -n 1 | cut -d: -f1
}

before() { # before FIRST SECOND: the first call came before the second
  a=$(line_of "$1")
  b=$(line_of "$2")
  if [ -n "$a" ] && [ -n "$b" ] && [ "$a" -lt "$b" ]; then pass; else bad "'$1' (line '$a') should come before '$2' (line '$b')"; fi
}

output_has() {
  if grep -q -F -- "$1" "$dir/out"; then pass; else bad "the output should say '$1'"; sed 's/^/    | /' "$dir/out" >&2; fi
}

summary_has() {
  if grep -q -F -- "$1" "$GITHUB_STEP_SUMMARY"; then pass; else bad "the job summary should say '$1'"; fi
}

smoke_runs() { # smoke_runs COUNT
  if [ -f "$dir/smoke.log" ]; then n=$(wc -l < "$dir/smoke.log" | tr -d ' '); else n=0; fi
  equal "number of smoke tests" "$n" "$1"
}

finished_within() { # finished_within SECONDS: a signal is answered at once, not after the work in hand
  if [ "$elapsed" -lt "$1" ]; then pass; else bad "release.sh took ${elapsed}s; it should have stopped within ${1}s (the fake smoke test runs for 25s)"; fi
}

smoke_stopped() { # release.sh told the smoke test it was waiting for to stop, and did not let it finish
  n=0
  while [ ! -f "$dir/smoke.terminated" ] && [ "$n" -lt 30 ]; do
    sleep 0.1
    n=$((n + 1))
  done
  if [ -f "$dir/smoke.terminated" ]; then pass; else bad "release.sh did not stop the smoke test it was waiting for"; fi
  if [ -f "$dir/smoke.finished" ]; then bad "the smoke test ran to its end: release.sh waited for it"; else pass; fi
}

traffic_is() { # traffic_is JSON
  equal "traffic" "$(state '.traffic')" "$1"
}

job_image() { # job_image JOB EXPECTED
  equal "image of $1" "$(state ".jobs[\"$1\"]")" "\"$2\""
}

# --- Everything passes ----------------------------------------------------------------------------

scenario "everything passes"
run_release "$image"
exit_status 0
called "run jobs update $GCP_MIGRATE_JOB --image $image"
called "run jobs execute $GCP_MIGRATE_JOB --wait"
called "run services update $GCP_SERVICE --image $image --no-traffic --tag candidate"
called "run services update-traffic $GCP_SERVICE --to-revisions $new=100 --remove-tags candidate"
called "run jobs update $GCP_WORKER_JOB --image $image"
before "run jobs execute $GCP_MIGRATE_JOB" "run services update $GCP_SERVICE"
before "run services update $GCP_SERVICE" "run services update-traffic"
before "run services update-traffic" "run jobs update $GCP_WORKER_JOB"
traffic_is "{\"$new\":100}"
equal "tags left" "$(state '.tags')" "{}"
job_image "$GCP_MIGRATE_JOB" "$image"
job_image "$GCP_WORKER_JOB" "$image"
equal "addresses smoke-tested" "$(tr '\n' ' ' < "$dir/smoke.log")" "$candidate_url $live_url "
summary_has "Deploy to Cloud Run: succeeded"
summary_has "$new"
summary_has "--to-revisions=$old=100"
equal "step output" "$(tr '\n' ' ' < "$GITHUB_OUTPUT")" "revision=$new url=$live_url "

scenario "the first deploy, when the service follows its latest revision" follows-latest
run_release "$image"
exit_status 0
traffic_is "{\"$new\":100}"
job_image "$GCP_WORKER_JOB" "$image"
smoke_runs 2

scenario "inside GitHub Actions the log is grouped and a failure is an annotation"
run_release GITHUB_ACTIONS=true FAKE_FAIL=migrate_execute "$image"
exit_status 1
output_has "::group::Migrations"
output_has "::error title=Release::The migrate job failed"
output_has "::endgroup::"

scenario "the candidate tag is configurable"
run_release GCP_CANDIDATE_TAG=canary "$image"
exit_status 0
called "--tag canary"
called "--remove-tags canary"
equal "first address smoke-tested" "$(head -n 1 "$dir/smoke.log")" "https://canary---logistics-tracker-123456789012.asia-southeast1.run.app"

scenario "without the urls annotation the addresses the service reports are tested"
run_release FAKE_FAIL=no_urls_annotation "$image"
exit_status 0
equal "addresses smoke-tested" "$(tr '\n' ' ' < "$dir/smoke.log")" \
  "https://candidate---logistics-tracker-h4sh3dh4sh-as.a.run.app https://logistics-tracker-h4sh3dh4sh-as.a.run.app "

scenario "a run repeated for the revision that already exists"
run_release FAKE_FAIL=same_revision "$image"
exit_status 0
traffic_is "{\"$old\":100}"
smoke_runs 2

# --- Failures before any new revision exists ------------------------------------------------------

scenario "the service cannot be read"
run_release FAKE_FAIL=describe "$image"
exit_status 1
not_called "run jobs"
not_called "run services update"
output_has "Nothing was changed"

scenario "the migrate job cannot be updated"
run_release FAKE_FAIL=migrate_update "$image"
exit_status 1
not_called "run jobs execute"
not_called "run services update"
not_called "update-traffic"
job_image "$GCP_WORKER_JOB" hello
traffic_is "{\"$old\":100}"
smoke_runs 0
output_has "Nothing was deployed"

scenario "the migrations fail"
run_release FAKE_FAIL=migrate_execute "$image"
exit_status 1
called "run jobs execute $GCP_MIGRATE_JOB --wait"
not_called "run services update"
not_called "update-traffic"
not_called "run jobs update $GCP_WORKER_JOB"
job_image "$GCP_WORKER_JOB" hello
traffic_is "{\"$old\":100}"
smoke_runs 0
output_has "No new revision was created and the previous revision keeps serving"
summary_has "Deploy to Cloud Run: failed"
summary_has "migrations"

# --- Failures with a new revision that has no traffic ---------------------------------------------

scenario "the new revision cannot be created"
run_release FAKE_FAIL=service_update "$image"
exit_status 1
not_called "update-traffic"
not_called "run jobs update $GCP_WORKER_JOB"
job_image "$GCP_WORKER_JOB" hello
traffic_is "{\"$old\":100}"
smoke_runs 0

scenario "the tag has no address"
run_release FAKE_FAIL=no_tag_url "$image"
exit_status 1
not_called "update-traffic"
traffic_is "{\"$old\":100}"
smoke_runs 0
output_has "reports no address for the tag"

scenario "the candidate fails its smoke test"
run_release FAKE_SMOKE_FAIL=candidate "$image"
exit_status 1
not_called "update-traffic"
not_called "run jobs update $GCP_WORKER_JOB"
job_image "$GCP_WORKER_JOB" hello
traffic_is "{\"$old\":100}"
equal "the failed candidate stays tagged" "$(state '.tags')" "{\"candidate\":\"$new\"}"
smoke_runs 1
output_has "Traffic never moved"
summary_has "smoke test of the candidate"

# --- Traffic must not reach a revision that has not passed ----------------------------------------

scenario "gcloud ignores --no-traffic"
run_release FAKE_FAIL=leak_traffic "$image"
exit_status 1
smoke_runs 0
traffic_is "{\"$old\":100}"
not_called "run jobs update $GCP_WORKER_JOB"
output_has "has been put back on $old"
summary_has "put back on $old"

scenario "gcloud ignores --no-traffic and traffic cannot be put back"
run_release FAKE_FAIL=leak_traffic,restore "$image"
exit_status 1
smoke_runs 0
output_has "could not be put back"
summary_has "UNKNOWN"

# --- Moving traffic -------------------------------------------------------------------------------

scenario "moving traffic fails"
run_release FAKE_FAIL=promote "$image"
exit_status 1
traffic_is "{\"$old\":100}"
not_called "run jobs update $GCP_WORKER_JOB"
smoke_runs 1
output_has "The previous revision keeps serving"

scenario "moving traffic fails part way"
run_release FAKE_FAIL=promote_partial "$image"
exit_status 1
traffic_is "{\"$old\":100}"
not_called "run jobs update $GCP_WORKER_JOB"
call_count "run services update-traffic" 2
smoke_runs 1

scenario "moving traffic claims success and does nothing"
run_release FAKE_FAIL=promote_noop "$image"
exit_status 1
traffic_is "{\"$old\":100}"
not_called "run jobs update $GCP_WORKER_JOB"
output_has "Traffic did not end up on $new"

# --- After traffic moved --------------------------------------------------------------------------

scenario "the live address fails its smoke test"
run_release FAKE_SMOKE_FAIL=live "$image"
exit_status 1
traffic_is "{\"$old\":100}"
not_called "run jobs update $GCP_WORKER_JOB"
job_image "$GCP_WORKER_JOB" hello
smoke_runs 2
call_count "run services update-traffic" 2
called "run services update-traffic $GCP_SERVICE --to-revisions $old=100"
output_has "traffic was put back on $old"
output_has "the host tested was logistics-tracker-123456789012.asia-southeast1.run.app"
output_has "add it to extra_allowed_hosts"

scenario "the live address fails and traffic cannot be put back"
run_release FAKE_SMOKE_FAIL=live FAKE_FAIL=restore "$image"
exit_status 1
traffic_is "{\"$new\":100}"
output_has "Roll back by hand"
summary_has "UNKNOWN"

scenario "the worker job cannot be updated"
run_release FAKE_FAIL=worker_update "$image"
exit_status 1
traffic_is "{\"$new\":100}"
job_image "$GCP_WORKER_JOB" hello
output_has "The new revision is serving"
summary_has "moved to $new"

# --- A cancelled run ------------------------------------------------------------------------------
# A cancelled workflow run sends the script SIGINT and then SIGTERM; the fakes send one at the moment
# the scenario names, from inside the call release.sh is waiting for. The rule: if traffic was moved
# and the live smoke test has not yet passed, put it back; after that, leave the new revision serving.

scenario "cancelled while the live address is being tested"
run_release FAKE_SMOKE_SIGNAL=live "$image"
exit_status 143
finished_within 15
smoke_stopped
traffic_is "{\"$old\":100}"
not_called "run jobs update $GCP_WORKER_JOB"
job_image "$GCP_WORKER_JOB" hello
call_count "run services update-traffic" 2
called "run services update-traffic $GCP_SERVICE --to-revisions $old=100"
output_has "interrupted by SIGTERM during: smoke test of the live address"
output_has "has not passed its live smoke test, so putting traffic back"
summary_has "interrupted by SIGTERM during: smoke test of the live address"
summary_has "put back on $old"

scenario "SIGINT is handled like SIGTERM"
run_release FAKE_SMOKE_SIGNAL=live FAKE_SIGNAL_NAME=INT "$image"
exit_status 130
finished_within 15
smoke_stopped
traffic_is "{\"$old\":100}"
output_has "interrupted by SIGINT"

scenario "cancelled while the candidate is being tested: traffic never moved"
run_release FAKE_SMOKE_SIGNAL=candidate "$image"
exit_status 143
finished_within 15
smoke_stopped
not_called "update-traffic"
not_called "run jobs update $GCP_WORKER_JOB"
traffic_is "{\"$old\":100}"
equal "the candidate stays tagged" "$(state '.tags')" "{\"candidate\":\"$new\"}"
smoke_runs 1
summary_has "| Traffic | unchanged |"
summary_has "interrupted by SIGTERM during: smoke test of the candidate"

scenario "cancelled while traffic is being moved"
# The signal arrives while the call that moves traffic is running, so it is acted on after the call has
# returned; traffic was marked as at risk before the call, so it is put back.
run_release FAKE_SIGNAL=promote "$image"
exit_status 143
traffic_is "{\"$old\":100}"
call_count "run services update-traffic" 2
not_called "run jobs update $GCP_WORKER_JOB"
smoke_runs 1
summary_has "put back on $old"

scenario "cancelled during the migrations: nothing was deployed"
run_release FAKE_SIGNAL=migrate_execute "$image"
exit_status 143
not_called "run services update"
not_called "update-traffic"
traffic_is "{\"$old\":100}"
output_has "interrupted by SIGTERM during: migrations"

scenario "cancelled after the live check passed: the verified revision keeps serving"
# Undoing a deploy that passed both smoke tests because the worker job was still being updated would be worse
# than leaving it.
run_release FAKE_SIGNAL=worker_update "$image"
exit_status 143
traffic_is "{\"$new\":100}"
call_count "run services update-traffic" 1
smoke_runs 2
output_has "interrupted by SIGTERM during: updating the worker job"
summary_has "moved to $new"

scenario "a second signal while traffic is being put back does not cut the cleanup short"
# The runner follows SIGINT with SIGTERM: the first stops the run, the second arrives during the cleanup.
run_release FAKE_SMOKE_SIGNAL=live FAKE_SIGNAL=restore "$image"
exit_status 143
traffic_is "{\"$old\":100}"
call_count "run services update-traffic" 2
summary_has "put back on $old"

scenario "cancelled, and traffic cannot be put back"
run_release FAKE_SMOKE_SIGNAL=live FAKE_FAIL=restore "$image"
exit_status 143
traffic_is "{\"$new\":100}"
call_count "run services update-traffic" 2
summary_has "UNKNOWN"

# --- Other ways to stop with traffic on a revision that has not passed its live check -------------

scenario "the service reports no address once traffic has moved"
run_release FAKE_FAIL=no_live_url "$image"
exit_status 1
traffic_is "{\"$old\":100}"
smoke_runs 1
call_count "run services update-traffic" 2
not_called "run jobs update $GCP_WORKER_JOB"
output_has "which has not passed a live check, so it will be put back"
summary_has "put back on $old"

scenario "the service cannot be read to confirm the move"
run_release FAKE_FAIL=describe_moved "$image"
exit_status 1
traffic_is "{\"$old\":100}"
smoke_runs 1
call_count "run services update-traffic" 2
not_called "run jobs update $GCP_WORKER_JOB"
output_has "cannot be read to confirm it, so it will be put back"
summary_has "put back on $old"

# --- Bad use --------------------------------------------------------------------------------------

scenario "a setting is missing"
run_release GCP_WORKER_JOB="" "$image"
exit_status 2
equal "no gcloud call" "$(wc -c < "$dir/calls.log" | tr -d ' ')" "0"
output_has "GCP_WORKER_JOB is not set"

scenario "no image is given"
run_release
exit_status 2
equal "no gcloud call" "$(wc -c < "$dir/calls.log" | tr -d ' ')" "0"

scenario "an image reference with a shell metacharacter"
run_release 'app:1; rm -rf /'
exit_status 2
equal "no gcloud call" "$(wc -c < "$dir/calls.log" | tr -d ' ')" "0"
output_has "IMAGE holds a character that is not allowed"

scenario "a tag that is not a valid name"
run_release GCP_CANDIDATE_TAG=Bad_Tag "$image"
exit_status 2
equal "no gcloud call" "$(wc -c < "$dir/calls.log" | tr -d ' ')" "0"

scenario "a call this test does not know"
# Proves the fake is strict: the script is not supposed to make calls it does not know about.
FAKE_GCLOUD_DIR=$dir sh -c 'gcloud run services delete x' > "$dir/out" 2>&1
rc=$?
exit_status 99

echo
if [ "$failures" -eq 0 ]; then
  echo "release.test.sh: all $checks checks passed"
else
  echo "release.test.sh: $failures of $checks checks failed" >&2
  exit 1
fi

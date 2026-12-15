#!/bin/sh
# Roll one image out to Cloud Run: migrate, stage a candidate revision, smoke-test it, and only then move
# traffic to it and update the worker job. This is what .github/workflows/deploy.yml runs after it has
# pushed the image; it is a script, not workflow steps, so its control flow can be tested with a fake
# gcloud (deploy/gcp/tests/release.test.sh) and so an operator can run it by hand.
#
#   deploy/gcp/release.sh IMAGE
#
# IMAGE is the full reference of an image that is already in Artifact Registry, for example
# europe-west1-docker.pkg.dev/PROJECT_ID/logistics-tracker/app:0123456789abcdef0123456789abcdef01234567.
#
# Needs gcloud (signed in as an account that may update the service and the two jobs: the deploy account
# Terraform creates), jq and curl. Settings, from the environment:
#
#   GCP_PROJECT_ID, GCP_REGION, GCP_SERVICE, GCP_MIGRATE_JOB, GCP_WORKER_JOB      required
#   GCP_CANDIDATE_TAG     the traffic tag for the candidate (default "candidate"). Its address is in the
#                         application's ALLOWED_HOSTS (Terraform's candidate_tag local), so it must match.
#   SMOKE_WAIT_SECONDS    how long each smoke test waits for the health check (default 120)
#   RELEASE_SMOKE         the smoke test to run (default: smoke.sh beside this file); for tests
#   GITHUB_STEP_SUMMARY, GITHUB_OUTPUT, GITHUB_ACTIONS     used when set (a GitHub Actions step)
#
# The sequence, and what a failure at each step leaves behind:
#
#   1. Read the service: which revisions serve traffic now. Nothing changes.
#   2. Migrate: point the migrate job at IMAGE and run it to completion. Fails: no new revision exists and
#      the previous one keeps serving (the migrations that did run stay applied; each is one transaction,
#      and every migration is written to work under the previous release, so that is safe).
#   3. Stage: `gcloud run services update --image IMAGE --no-traffic --tag CANDIDATE` creates the new
#      revision, reachable only at its tag's address. Then check that traffic did not move; if it did
#      (it should not), put it back and stop. Fails: the previous revision keeps serving.
#   4. Smoke-test the candidate at its tag's address (read from the service, not built by hand). Fails:
#      traffic never moved; the candidate stays tagged, with no traffic, so it can be looked at.
#   5. Move 100% of traffic to the candidate (and drop the tag), then check that it took.
#   6. Smoke-test the live address. Fails: traffic is put back on the previous revision(s).
#   7. Point the worker job at IMAGE. Fails: the new revision is already serving; only the worker lags
#      until the next run, which the exit status says.
#
# The previous revision therefore keeps serving unless the new one passed its smoke test at both
# addresses. Exit status: 0 done, 1 a step failed (the message says which), 2 bad usage or settings,
# 143 or 130 the run was cancelled (SIGTERM, SIGINT).
#
# Cancelling. A cancelled workflow run sends this script SIGINT and then SIGTERM. The traps below turn both
# into an ordinary exit, so the cleanup at the end of the script runs, and the cleanup does one thing about
# traffic: if traffic was moved (step 5) and the live smoke test (step 6) had not yet passed, it puts traffic
# back on the previous revision, because a revision that has not passed its live check must not be left
# serving. A cancel after step 6 leaves the verified revision serving: undoing a deploy that passed both
# tests because the worker job was still being updated (step 7) would be worse. The smoke tests are run in
# the background and waited for, so a signal is handled at once instead of after the test; a gcloud call is
# waited for in the foreground, so a signal during one is handled as soon as it returns (they are short, and
# traffic is marked as at risk before the one that moves it). SIGKILL (the runner's last resort, and the
# job's timeout) runs nothing, so after a run was killed, read where traffic is:
#   gcloud run services describe SERVICE --region REGION --format='value(status.traffic)'

set -eu

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
smoke=${RELEASE_SMOKE:-$here/smoke.sh}
in_actions=${GITHUB_ACTIONS:-}

stage="starting"
outcome="failed"
traffic="unchanged"
before=""
cand_rev=""
cand_url=""
live_url=""
# "yes" from just before traffic is moved until the live smoke test has passed (or traffic is put back, or
# the script has given up on putting it back): the window in which a stop must undo the move.
unverified="no"
# The smoke test running in the background, so that a signal can stop it.
child=""
# Why the run stopped early, for the summary.
note=""

# --- Output ---------------------------------------------------------------------------------------

say() {
  echo "release: $*"
}

error() {
  if [ "$in_actions" = true ]; then
    echo "::error title=Release::$*"
  else
    echo "release: ERROR: $*" >&2
  fi
}

group() {
  if [ "$in_actions" = true ]; then
    echo "::group::$1"
  else
    echo
    echo "== $1"
  fi
}

endgroup() {
  if [ "$in_actions" = true ]; then
    echo "::endgroup::"
  fi
}

fail() {
  endgroup
  error "$1"
  exit 1
}

usage() {
  echo "usage: $0 IMAGE   (settings come from the environment; see the top of this file)" >&2
  exit 2
}

bad_settings() {
  echo "release: $1" >&2
  exit 2
}

# The summary of the run, as Markdown on standard output.
write_summary() {
  echo "### Deploy to Cloud Run: $outcome"
  echo
  echo "| | |"
  echo "|---|---|"
  echo "| Image | \`$image\` |"
  echo "| Step reached | $stage |"
  echo "| New revision | \`${cand_rev:-none}\` |"
  echo "| Live address | ${live_url:-not reached} |"
  echo "| Traffic | $traffic |"
  echo "| Serving before | \`${before:-nothing}\` |"
  if [ -n "$note" ]; then
    echo "| Note | $note |"
  fi
  if [ -n "$before" ]; then
    echo
    echo "To roll back by hand:"
    echo
    echo "\`\`\`sh"
    echo "gcloud run services update-traffic $GCP_SERVICE --to-revisions=$before --region=$GCP_REGION --project=$GCP_PROJECT_ID"
    echo "\`\`\`"
  fi
}

# Runs on the way out, whatever happened: put traffic back if it was moved and the new revision has not yet
# passed its live check, then write the summary (the job summary in a GitHub Actions step, else the
# terminal) and keep the exit status. Every explicit failure path that moved traffic has already put it back
# (restore_traffic clears `unverified`), so this only acts when the script stopped somewhere it did not
# expect to: a signal, or a failure to read the service after the move.
finish() {
  status=$?
  # A second signal (the runner follows SIGINT with SIGTERM, then SIGKILL) must not cut the cleanup short.
  trap '' INT TERM
  trap - EXIT
  if [ "$outcome" != succeeded ] && [ "$unverified" = yes ]; then
    say "stopping with traffic on ${cand_rev:-the new revision}, which has not passed its live smoke test, so putting traffic back"
    restore_traffic || true
  fi
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    write_summary >> "$GITHUB_STEP_SUMMARY"
  else
    write_summary
  fi
  exit "$status"
}

# --- Arguments and settings -----------------------------------------------------------------------

[ "$#" -eq 1 ] || usage
image=$1
[ -n "$image" ] || bad_settings "the image reference is empty"

for name in GCP_PROJECT_ID GCP_REGION GCP_SERVICE GCP_MIGRATE_JOB GCP_WORKER_JOB; do
  eval "value=\${$name:-}"
  [ -n "$value" ] || bad_settings "$name is not set"
done
tag=${GCP_CANDIDATE_TAG:-candidate}

# Everything below goes into gcloud's argument list and (for the tag) into a URL, so refuse anything that
# is not plainly a name.
for pair in "GCP_PROJECT_ID=$GCP_PROJECT_ID" "GCP_REGION=$GCP_REGION" "GCP_SERVICE=$GCP_SERVICE" \
  "GCP_MIGRATE_JOB=$GCP_MIGRATE_JOB" "GCP_WORKER_JOB=$GCP_WORKER_JOB" "IMAGE=$image"; do
  case ${pair#*=} in
    *[!A-Za-z0-9._:/@-]*) bad_settings "${pair%%=*} holds a character that is not allowed in a name" ;;
  esac
done
case $tag in
  [a-z]*) ;;
  *) bad_settings "GCP_CANDIDATE_TAG must start with a lower-case letter" ;;
esac
case $tag in
  *[!a-z0-9-]* | *-) bad_settings "GCP_CANDIDATE_TAG must be lower-case letters, digits and hyphens, not ending in a hyphen" ;;
esac
case $image in
  *[!A-Za-z0-9._:/@-]* | -*) bad_settings "the image reference is not valid" ;;
esac
command -v gcloud > /dev/null 2>&1 || bad_settings "gcloud is required"
command -v jq > /dev/null 2>&1 || bad_settings "jq is required"

# SIGTERM and SIGINT become an exit, which runs `finish` above. (In dash, which is /bin/sh on Ubuntu, the EXIT
# trap does not run when the shell is killed by a signal it has no trap for.) The status is the usual 128
# plus the signal number.
interrupted() { # interrupted SIGNAL STATUS
  trap '' INT TERM
  if [ -n "$child" ]; then
    kill "$child" > /dev/null 2>&1 || true
  fi
  note="interrupted by $1 during: $stage"
  say "$note"
  exit "$2"
}
trap 'interrupted SIGTERM 143' TERM
trap 'interrupted SIGINT 130' INT
trap finish EXIT

# --- gcloud ---------------------------------------------------------------------------------------

gc() {
  gcloud "$@" --project "$GCP_PROJECT_ID" --region "$GCP_REGION" --quiet
}

describe_service() {
  gc run services describe "$GCP_SERVICE" --format=json
}

# "revision=percent,revision=percent" for the revisions that take traffic, sorted, from the service's JSON
# on stdin. Comparing two of these is how "did traffic move?" is answered; the same text is what
# `update-traffic --to-revisions` takes to put it back. A revision that serves through "latest" shows up
# under its own name, so a service that was set to follow the latest revision compares equal to the same
# service after gcloud pins it (which is what --no-traffic does).
serving() {
  jq -r '[.status.traffic[]? | select((.percent // 0) > 0) | {revision: (.revisionName // "LATEST"), percent: .percent}]
    | group_by(.revision)
    | map("\(.[0].revision)=\(map(.percent) | add)")
    | join(",")'
}

# The revision, and the address, that carry the candidate tag.
tagged_revision() {
  jq -r --arg tag "$tag" '[.status.traffic[]? | select(.tag == $tag) | .revisionName // empty][0] // empty'
}

tagged_url() {
  jq -r --arg tag "$tag" '[.status.traffic[]? | select(.tag == $tag) | .url // empty][0] // empty'
}

# Cloud Run gives a service two addresses: https://NAME-PROJECTNUMBER.REGION.run.app and an older, hashed
# https://NAME-HASH-XX.a.run.app. `status.url` and each tag's `url` are the HASHED one (seen on the first real
# deploy, 15 Dec 2026, where the candidate failed its smoke test with a 400 for that reason); the name-based one
# is listed in the run.googleapis.com/urls annotation. ALLOWED_HOSTS holds the name-based form, the only one
# Terraform can know before the service exists, so that is the form tested. A tag's name-based address is
# https://TAG---NAME-PROJECTNUMBER.REGION.run.app (Cloud Run's documented form; Terraform allows the same name).
# Prints the name-based service address, or nothing.
name_based_url() {
  jq -r --arg suffix ".$GCP_REGION.run.app" '
    (.metadata.annotations["run.googleapis.com/urls"]? // "[]") as $urls
    | [$urls | fromjson? | .[]? | strings | select(startswith("https://") and endswith($suffix))][0] // empty'
}

# prefer_name_based REPORTED [TAG]: the name-based form of an address the service reported, if it has one.
prefer_name_based() {
  base=$(printf '%s' "$service_json" | name_based_url)
  if [ -z "$base" ]; then
    printf '%s' "$1"
  elif [ -n "${2:-}" ]; then
    printf 'https://%s---%s' "$2" "${base#https://}"
  else
    printf '%s' "$base"
  fi
}

# Put traffic back as it was before this run. Says so, and fails loudly, if it cannot.
restore_traffic() {
  # One attempt: whether or not it works, nothing may try again behind its back (`finish` would).
  unverified="no"
  if [ -z "$before" ]; then
    say "no revision was serving before this run, so there is nothing to put back"
    return 1
  fi
  say "putting traffic back on $before"
  if gc run services update-traffic "$GCP_SERVICE" --to-revisions "$before"; then
    traffic="put back on $before"
  else
    traffic="UNKNOWN: could not put it back on $before; check the service"
    return 1
  fi
}

# Run the smoke test against an address and return its status. It runs in the background and is waited for,
# because a shell does not act on a signal until a foreground command has finished, and a smoke test can run
# for minutes (it waits for a cold start). `wait` returns at once when a trapped signal arrives, and the trap
# stops the test (`interrupted`).
run_smoke() { # run_smoke ADDRESS
  SMOKE_WAIT_SECONDS=${SMOKE_WAIT_SECONDS:-120} sh "$smoke" "$1" &
  child=$!
  smoke_status=0
  wait "$child" || smoke_status=$?
  child=""
  return "$smoke_status"
}

# --- 1. What is serving now -----------------------------------------------------------------------

stage="reading the service"
group "Reading the service $GCP_SERVICE"
service_json=$(describe_service) || fail "Cannot read the service $GCP_SERVICE in $GCP_REGION. Has terraform apply been run, and does this account hold roles/run.developer on it? Nothing was changed."
before=$(printf '%s' "$service_json" | serving) || fail "gcloud did not return the service as JSON, which this script needs. Nothing was changed."
say "serving now: ${before:-nothing}"
endgroup

# --- 2. Migrate -----------------------------------------------------------------------------------

stage="migrations"
group "Migrations: $GCP_MIGRATE_JOB runs $image"
gc run jobs update "$GCP_MIGRATE_JOB" --image "$image" ||
  fail "Could not point the migrate job at the new image. Nothing was deployed and the previous revision keeps serving."
gc run jobs execute "$GCP_MIGRATE_JOB" --wait ||
  fail "The migrate job failed (see its logs, linked above). No new revision was created and the previous revision keeps serving. Migrations that finished before the failure stay applied; they are written to work under the previous release."
endgroup

# --- 3. The candidate revision --------------------------------------------------------------------

stage="creating the candidate revision"
group "Creating the new revision, tagged $tag, with no traffic"
gc run services update "$GCP_SERVICE" --image "$image" --no-traffic --tag "$tag" ||
  fail "Could not create the new revision (the reason is above: often it cannot start, for example a startup probe that never passes). It took no traffic; the previous revision keeps serving."
service_json=$(describe_service) || fail "Cannot read the service after creating the revision. Check traffic by hand: gcloud run services describe $GCP_SERVICE --region $GCP_REGION"
cand_rev=$(printf '%s' "$service_json" | tagged_revision)
cand_url=$(printf '%s' "$service_json" | tagged_url)
[ -n "$cand_rev" ] || fail "No revision carries the tag $tag after the update, so there is nothing to test. The previous revision keeps serving."
[ -n "$cand_url" ] || fail "Revision $cand_rev is tagged $tag but the service reports no address for the tag, so it cannot be tested. The previous revision keeps serving."
cand_url=$(prefer_name_based "$cand_url" "$tag")
say "candidate: $cand_rev at $cand_url"
now=$(printf '%s' "$service_json" | serving)
if [ "$now" != "$before" ]; then
  say "traffic moved when it should not have: it was '$before' and is '$now'"
  restore_traffic || fail "Traffic moved to the new revision before it was tested and could not be put back. Put it back by hand: gcloud run services update-traffic $GCP_SERVICE --to-revisions=$before --region $GCP_REGION"
  fail "Traffic moved to the new revision before it was tested (gcloud did not honour --no-traffic). It has been put back on $before and nothing was deployed."
fi
endgroup

# --- 4. Test the candidate ------------------------------------------------------------------------

stage="smoke test of the candidate"
group "Smoke test of the candidate at $cand_url"
run_smoke "$cand_url" || {
  case $cand_url in
    https://"$tag"---*."$GCP_REGION".run.app) ;;
    *) say "note: the candidate's address is not the name-based https://$tag---SERVICE-PROJECTNUMBER.$GCP_REGION.run.app form. The application only accepts the host names in its ALLOWED_HOSTS (Terraform lists that form), so a 400 above means this address is not among them" ;;
  esac
  fail "The smoke test of $cand_rev failed (the failing check is above). Traffic never moved: $before keeps serving. The candidate stays tagged $tag with no traffic, at $cand_url, so it can be inspected."
}
endgroup

# --- 5. Move traffic ------------------------------------------------------------------------------

stage="moving traffic"
group "Moving 100% of traffic to $cand_rev"
# From here until the live smoke test passes, stopping for any reason must undo the move (`finish`). It is set
# BEFORE the call, because a signal that arrives during the call is only handled once it has returned, and
# the move may have happened by then.
unverified="yes"
if ! gc run services update-traffic "$GCP_SERVICE" --to-revisions "$cand_rev=100" --remove-tags "$tag"; then
  # A failed call should have changed nothing, but check rather than assume.
  service_json=$(describe_service) || fail "Moving traffic failed and the service cannot be read to see where traffic is. It will be put back on $before if it can be; check by hand: gcloud run services describe $GCP_SERVICE --region $GCP_REGION"
  now=$(printf '%s' "$service_json" | serving)
  if [ "$now" != "$before" ]; then
    restore_traffic || fail "Moving traffic failed part way and traffic could not be put back on $before. Put it back by hand: gcloud run services update-traffic $GCP_SERVICE --to-revisions=$before --region $GCP_REGION"
  else
    unverified="no"
  fi
  fail "Moving traffic to $cand_rev failed. The previous revision keeps serving."
fi
service_json=$(describe_service) || fail "Traffic was moved but the service cannot be read to confirm it, so it will be put back on $before if it can be. Check by hand: gcloud run services describe $GCP_SERVICE --region $GCP_REGION"
now=$(printf '%s' "$service_json" | serving)
if [ "$now" != "$cand_rev=100" ]; then
  say "after the move traffic is '$now', not '$cand_rev=100'"
  restore_traffic || true
  fail "Traffic did not end up on $cand_rev. It was put back on the previous revision where possible; check: gcloud run services describe $GCP_SERVICE --region $GCP_REGION"
fi
traffic="moved to $cand_rev"
live_url=$(printf '%s' "$service_json" | jq -r '.status.url // empty')
[ -z "$live_url" ] || live_url=$(prefer_name_based "$live_url")
endgroup

# --- 6. Test what people now reach ----------------------------------------------------------------

stage="smoke test of the live address"
[ -n "$live_url" ] || fail "The service reports no address, so the live revision cannot be tested. Traffic is on $cand_rev, which has not passed a live check, so it will be put back on $before if it can be."
group "Smoke test of the live address $live_url"
run_smoke "$live_url" || {
  say "the live address failed the smoke test that the candidate passed; rolling back"
  say "note: the host tested was ${live_url#https://}, the address the service reports. The application only accepts the host names in its ALLOWED_HOSTS (Terraform lists the project-number run.app address, the public address and the candidate's), so a 400 in the output above means this host is not among them: add it to extra_allowed_hosts in Terraform, apply, and run the release again"
  restore_traffic || fail "The live address fails the smoke test and traffic could not be put back on $before. Roll back by hand: gcloud run services update-traffic $GCP_SERVICE --to-revisions=$before --region $GCP_REGION"
  fail "The live address failed the smoke test after traffic moved, so traffic was put back on $before."
}
# Verified: from here a stop (a cancelled run, a failure to update the worker) leaves the new revision serving.
unverified="no"
endgroup

# --- 7. The worker --------------------------------------------------------------------------------

stage="updating the worker job"
group "Worker: $GCP_WORKER_JOB runs $image"
gc run jobs update "$GCP_WORKER_JOB" --image "$image" ||
  fail "The new revision is serving, but the worker job could not be pointed at the new image, so it still runs the previous one (the schema is already the new one, which is safe by the migration rule). Run this workflow again to retry."
endgroup

stage="done"
outcome="succeeded"
say "revision $cand_rev is serving at $live_url"
if [ -n "${GITHUB_OUTPUT:-}" ]; then
  {
    echo "revision=$cand_rev"
    echo "url=$live_url"
  } >> "$GITHUB_OUTPUT"
fi

#!/bin/sh
# Prints the pinned image of one CI tool, read from the Dockerfile beside this script (see the comment
# at the top of that file for why the versions live there and nowhere else).
#
#   sh .github/ci-tools/image.sh terraform           the image, as <repository>:<tag>
#   sh .github/ci-tools/image.sh --tag terraform     just the <tag>
#
# Run it from anywhere: it finds the Dockerfile from its own path. Exit status 2 for a bad call and 1 for a
# tool the Dockerfile does not name.
set -eu

usage() {
  echo "usage: image.sh [--tag] NAME" >&2
  exit 2
}

tag_only=0
if [ "${1:-}" = "--tag" ]; then
  tag_only=1
  shift
fi
[ "$#" -eq 1 ] || usage
name=$1
case "$name" in
  '' | *[!a-z0-9-]*) usage ;;
esac

dockerfile="$(dirname "$0")/Dockerfile"
ref=$(sed -n "s/^FROM[[:space:]][[:space:]]*\([^[:space:]]*\)[[:space:]][[:space:]]*AS[[:space:]][[:space:]]*${name}[[:space:]]*\$/\1/p" "$dockerfile")
if [ -z "$ref" ]; then
  echo "image.sh: $dockerfile has no 'FROM <image>:<tag> AS $name' line" >&2
  exit 1
fi

if [ "$tag_only" -eq 1 ]; then
  ref=${ref%%@*} # a digest, if one is ever added, is not part of the tag
  tag=${ref##*:}
  # No colon at all (tag equals ref), or the last colon belongs to a registry port (the "tag" has a slash).
  if [ "$tag" = "$ref" ]; then
    echo "image.sh: '$ref' in $dockerfile has no tag" >&2
    exit 1
  fi
  case "$tag" in
    */*)
      echo "image.sh: '$ref' in $dockerfile has no tag" >&2
      exit 1
      ;;
  esac
  printf '%s\n' "$tag"
else
  printf '%s\n' "$ref"
fi

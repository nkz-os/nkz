#!/usr/bin/env bash
# Print the commit a CI guard compares the checked-out commit against.
#
# pull_request: the target branch tip, origin/<base>, as the guards always did.
# push: the commit before the push (PUSH_BEFORE, from github.event.before), else
#   HEAD's first parent. Never the branch tip fetched at run time: when merges
#   land back to back that tip is already ahead of the commit under test, and
#   comparing against it reports the newer commits' changes as regressions.
#
# Exits 1 with nothing printed when no base can be resolved.
set -u

if [ "${GITHUB_EVENT_NAME:-}" = "pull_request" ]; then
  base="${GITHUB_BASE_REF:-main}"
  if ! git rev-parse --verify --quiet "origin/$base^{commit}" >/dev/null; then
    git fetch --no-tags --depth=1 origin "$base" >/dev/null 2>&1 || true
  fi
  git rev-parse --verify --quiet "origin/$base^{commit}" >/dev/null || exit 1
  echo "origin/$base"
  exit 0
fi

has_commit() { git cat-file -e "$1^{commit}" 2>/dev/null; }

before="${PUSH_BEFORE:-}"
case "$before" in
  ""|0000000000000000000000000000000000000000) before="" ;;
esac
if [ -n "$before" ] && ! has_commit "$before"; then
  git fetch --no-tags --depth=1 origin "$before" >/dev/null 2>&1 || true
fi
if [ -z "$before" ] || ! has_commit "$before"; then
  if ! has_commit "HEAD^1"; then
    # Only this commit and its parent, not every branch the remote has.
    git fetch --no-tags --depth=2 origin "$(git rev-parse HEAD)" >/dev/null 2>&1 || true
  fi
  before=$(git rev-parse --verify --quiet "HEAD^1^{commit}") || exit 1
fi
echo "$before"

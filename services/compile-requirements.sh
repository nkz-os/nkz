#!/usr/bin/env bash
# Compile services/<service>/requirements.txt from its requirements.in: exact versions, with hashes.
#   ./compile-requirements.sh <service>                       keep the pinned versions, apply changes of the .in file
#   ./compile-requirements.sh <service> --upgrade             move everything to the latest allowed versions
#   ./compile-requirements.sh <service> --upgrade-package X   move one package
#   ./compile-requirements.sh --check                         fail when any compiled file does not match its .in file
# Only services with a requirements.in take part. The Python version is the one of the service's Dockerfile.
# Needs the uv version below (CI installs the same one).
set -euo pipefail
cd "$(dirname "$0")"

UV_VERSION="0.13.10"
found="$(uv --version | awk '{print $2}')"
if [ "$found" != "$UV_VERSION" ]; then
  echo "uv $UV_VERSION is required, found $found" >&2
  exit 2
fi

compile() {  # <service> <output file> [uv options]
  local service="$1" out="$2" python
  shift 2
  python="$(sed -nE 's/^FROM python:([0-9]+\.[0-9]+)-slim( .*)?$/\1/p' "$service/Dockerfile")"
  if ! [[ "$python" =~ ^[0-9]+\.[0-9]+$ ]]; then
    echo "$service: expected exactly one 'FROM python:X.Y-slim' in its Dockerfile" >&2
    return 2
  fi
  UV_CUSTOM_COMPILE_COMMAND="services/compile-requirements.sh $service" \
    uv pip compile "$service/requirements.in" --python-version "$python" \
    --python-platform x86_64-manylinux_2_28 --generate-hashes --quiet \
    "$@" -o "$out" >/dev/null
}

if [ "${1:-}" = "--check" ]; then
  # Over a copy of the committed files: a new release on the index never fails this check.
  tmp="$(mktemp -d)"
  trap 'rm -r -- "$tmp"' EXIT
  versions() { grep -E '^[A-Za-z0-9][^ ]*==' "$1" | sed 's/ .*//'; }
  status=0
  checked=0
  for source in */requirements.in; do
    [ -e "$source" ] || continue
    service="${source%/*}"
    cp "$service/requirements.txt" "$tmp/$service.txt"
    compile "$service" "$tmp/$service.txt"
    if ! diff <(versions "$service/requirements.txt") <(versions "$tmp/$service.txt"); then
      echo "$service/requirements.txt does not match its .in file: run services/compile-requirements.sh $service" >&2
      status=1
    fi
    checked=$((checked + 1))
  done
  if [ "$checked" -eq 0 ]; then
    echo "no requirements.in found: nothing was checked" >&2
    exit 2
  fi
  echo "checked $checked service(s)"
  exit "$status"
fi

service="${1:-}"
if [ -z "$service" ] || [ ! -f "$service/requirements.in" ]; then
  echo "usage: $0 <service with a requirements.in> [uv options] | --check" >&2
  exit 2
fi
shift
compile "$service" "$service/requirements.txt" "$@"

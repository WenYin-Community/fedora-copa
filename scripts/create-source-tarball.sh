#!/bin/bash
# Create the source tarball used by RPM/SRPM builds and the GitHub Release.
set -e

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION=$(grep '__version__' "$ROOT/copa/__init__.py" | sed 's/.*"\(.*\)"/\1/')
WORKDIR="$(mktemp -d)"
trap 'rm -rf "$WORKDIR"' EXIT

cp -r "$ROOT" "$WORKDIR/fedora-copa-${VERSION}"
rm -rf "$WORKDIR/fedora-copa-${VERSION}/.git"
rm -rf "$WORKDIR/fedora-copa-${VERSION}/.zcode"
tar czf "$ROOT/fedora-copa-${VERSION}.tar.gz" \
    -C "$WORKDIR" \
    --exclude='.zcode' --exclude='__pycache__' --exclude='*.pyc' \
    --exclude=build --exclude=dist --exclude='*.egg-info' \
    --exclude=.pytest_cache --exclude=.mypy_cache --exclude=.ruff_cache \
    --exclude=rpms --exclude=srpm --exclude='*.tar.gz' \
    "fedora-copa-${VERSION}"

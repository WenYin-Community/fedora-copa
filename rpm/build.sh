#!/bin/bash
# Build a noarch RPM from the current workspace.
set -e

cd "$(dirname "$0")/.."

PACKAGE="fedora-copa"
VERSION=$(awk '/^Version:/ {print $2; exit}' rpm/copa.spec)

echo "Building ${PACKAGE} ${VERSION} RPM..."
bash scripts/create-source-tarball.sh

mkdir -p build/RPMS build/SRPMS
rpmbuild -bb rpm/copa.spec \
    --define "_topdir $(pwd)/build" \
    --define "_sourcedir $(pwd)" \
    --target noarch

echo "Build complete!"
find build/RPMS -name "*.rpm" -type f

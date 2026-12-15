#!/bin/sh
# Build the Fedora package from the last commit. The result goes in dist/.
set -eu
cd "$(dirname "$0")/.."
SPEC=packaging/listenmark.spec
VERSION="$(sed -n 's/^Version: *//p' "$SPEC")"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p dist
git archive --prefix="listenmark-$VERSION/" -o "$WORK/listenmark-$VERSION.tar.gz" HEAD
rpmbuild -ba "$SPEC" --define "_topdir $WORK" --define "_sourcedir $WORK" \
  --define "_buildhost localhost" --define "_rpmdir $PWD/dist" --define "_srcrpmdir $PWD/dist" \
  --define "_build_name_fmt %%{NAME}-%%{VERSION}-%%{RELEASE}.%%{ARCH}.rpm"
ls dist/*.rpm

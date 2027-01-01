#!/bin/bash
# Builds the package: packaging/build.sh  ->  dist/vader5-studio-VERSION-1-any.pkg.tar.zst
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d) && trap 'rm -rf "$work"' EXIT
version=$(sed -n 's/^pkgver=//p' "$root/packaging/PKGBUILD")
cp "$root"/packaging/{PKGBUILD,vader5-studio.install} "$work"
tar -C "$root" --exclude=__pycache__ --exclude=./dist --exclude=./docs --exclude=./.git --transform "s|^\.|vader5-studio-$version|" \
  --owner=0 --group=0 -czf "$work/vader5-studio-$version.tar.gz" .
cd "$work"
PKGDEST=$work PACKAGER="Vader 5 Studio" BUILDDIR=$work/build makepkg -f
# .BUILDINFO lists every package on the build machine; keep it out of a shared package.
mkdir tree && bsdtar -xf vader5-studio-"$version"-1-any.pkg.tar.zst -C tree
cd tree && rm .BUILDINFO .MTREE
own=(--uid 0 --gid 0 --uname root --gname root)
bsdtar -czf .MTREE --format=mtree --options='!all,use-set,type,uid,gid,mode,time,size,sha256,link' "${own[@]}" .PKGINFO .INSTALL usr
mkdir -p "$root/dist"
bsdtar -cf - "${own[@]}" .MTREE .PKGINFO .INSTALL usr | zstd -q -19 -f -o "$root/dist/vader5-studio-$version-1-any.pkg.tar.zst"

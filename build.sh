#!/bin/sh
# Builds paczki/*.ipk and paczki/*.deb (needs dpkg-deb).
set -e
cd "$(dirname "$0")"
VERSION=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' src/plugin.py)
NAME=enigma2-plugin-extensions-bzyk83piconupdater
OLD=enigma2-plugin-extensions-piconupdater  # name up to 1.0.x
TARGET=/usr/lib/enigma2/python/Plugins/Extensions/Bzyk83PiconUpdater
ROOT=$(mktemp -d)
trap 'rm -rf "$ROOT"' EXIT
mkdir -p "$ROOT$TARGET" "$ROOT/DEBIAN" paczki
cp src/*.py src/plugin.png "$ROOT$TARGET/"
cat > "$ROOT/DEBIAN/control" <<EOF
Package: $NAME
Version: $VERSION
Description: Downloads and updates picons for the channels in your bouquets
Architecture: all
Section: extra
Priority: optional
Maintainer: bzyk83
Homepage: https://github.com/bzyk83/Bzyk83-Picon-Updater
Provides: $OLD
Replaces: $OLD
Conflicts: $OLD
EOF
cat > "$ROOT/DEBIAN/postinst" <<EOF
#!/bin/sh
echo "Bzyk83 Picon Updater $VERSION installed. Restart the Enigma2 GUI."
exit 0
EOF
cat > "$ROOT/DEBIAN/postrm" <<EOF
#!/bin/sh
[ "\$1" = "upgrade" ] && exit 0
[ "\$1" = "remove" ] || [ "\$1" = "purge" ] || exit 0
rm -rf $TARGET
exit 0
EOF
chmod 755 "$ROOT" "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/postrm"
find "$ROOT$TARGET" -type f -exec chmod 644 {} +
dpkg-deb --root-owner-group -Zgzip --build "$ROOT" "paczki/${NAME}_${VERSION}_all.deb" >/dev/null
cp "paczki/${NAME}_${VERSION}_all.deb" "paczki/${NAME}_${VERSION}_all.ipk"
ls -l paczki

#!/bin/sh
set -eu
src=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
destination=${1:-"$PWD"}
mkdir -p "$destination"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
install -d "$stage/DEBIAN" "$stage/usr/lib/naga-studio" "$stage/usr/bin" "$stage/usr/share/applications" "$stage/usr/lib/udev/rules.d" "$stage/usr/share/icons/hicolor/scalable/apps" "$stage/usr/share/doc/naga-studio"
cat > "$stage/DEBIAN/control" <<'CONTROL'
Package: naga-studio
Version: 1.2.4
Architecture: all
Maintainer: Naga Studio <maintainer@localhost>
Depends: python3 (>= 3.11), python3-pyside6.qtwidgets, python3-pyside6.qtdbus, python3-dbus-fast, bluez, qt6-translations-l10n
Section: utils
Priority: optional
Description: Configure Razer Naga Pro onboard profiles and magnetic side plates
 Visual USB, HyperSpeed and Bluetooth configurator for RZ01-0342.
CONTROL
cp -R "$src/nagasynapse" "$stage/usr/lib/naga-studio/"
find "$stage" -name __pycache__ -type d -prune -exec rm -rf '{}' +
install -m 644 "$src/LICENSE" "$stage/usr/share/doc/naga-studio/copyright"
install -m 644 "$src/packaging/70-nagasynapse.rules" "$stage/usr/lib/udev/rules.d/"
install -m 644 "$src/packaging/nagasynapse.desktop" "$stage/usr/share/applications/naga-studio.desktop"
install -m 644 "$src/nagasynapse/assets/nagasynapse.svg" "$stage/usr/share/icons/hicolor/scalable/apps/nagasynapse.svg"
for command in naga-studio naga-studio-cli; do
    module=nagasynapse
    if [ "$command" = "naga-studio-cli" ]; then module=nagasynapse.cli; fi
    printf '#!/bin/sh\nexport PYTHONPATH=/usr/lib/naga-studio\nexec /usr/bin/python3 -m %s "$@"\n' "$module" > "$stage/usr/bin/$command"
    chmod 755 "$stage/usr/bin/$command"
done
dpkg-deb --root-owner-group --build "$stage" "$destination/naga-studio_1.2.4_all.deb"

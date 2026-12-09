#!/bin/bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:?Pass a build directory}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
python_bin="${PYTHON_BIN:-python3}"
export PYINSTALLER_CONFIG_DIR="$out/cache"
"$python_bin" -m PyInstaller --noconfirm --windowed --name "Naga Studio" \
  --icon "$root/mac/App/NagaStudio.icns" --osx-bundle-identifier local.nagastudio.editor \
  --paths "$root/linux" --hidden-import hid --hidden-import bleak.backends.corebluetooth.client \
  --hidden-import bleak.backends.corebluetooth.scanner --hidden-import CoreBluetooth._metadata \
  --add-data "$root/linux/nagasynapse/assets:nagasynapse/assets" \
  --workpath "$out/build" --distpath "$out/dist" --specpath "$out" "$root/linux/start_mac.py"
app="$out/dist/Naga Studio.app"
mkdir -p "$app/Contents/Resources/licenses"
cp "$root/linux/LICENSE" "$app/Contents/Resources/licenses/Naga-Synapse-GPL-2.txt"
cp -R "$root/licenses/." "$app/Contents/Resources/licenses/"
cp "$root/docs/Руководство.md" "$app/Contents/Resources/README.md"
"$python_bin" - "$app/Contents/Info.plist" <<'PY'
import plistlib, sys
from pathlib import Path
plist = Path(sys.argv[1])
info = plistlib.loads(plist.read_bytes())
info.update(CFBundleDisplayName="Naga Studio", CFBundleShortVersionString="1.2.4", CFBundleVersion="11",
            NSBluetoothAlwaysUsageDescription="Naga Studio читает и записывает настройки вашей Razer Naga Pro по Bluetooth.")
plist.write_bytes(plistlib.dumps(info))
PY
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
plutil -extract NSBluetoothAlwaysUsageDescription raw -expect string "$app/Contents/Info.plist" >/dev/null

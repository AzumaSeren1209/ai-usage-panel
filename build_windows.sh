#!/usr/bin/env bash
# Uses ONLY an existing Wine; never installs Wine or accesses a game prefix.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
export WINEPREFIX="$HOME/.cache/ai-usage-panel-wine"
export WINEARCH=wow64 WINEDEBUG=-all WINEDLLOVERRIDES='winemenubuilder.exe=d;mscoree,mshtml=d'
WINE_BIN="${WINE_BIN:-/home/ziyuan/software/wine-portable/bin/wine}"
if [[ ! -x "$WINE_BIN" ]]; then
  WINE_BIN=/home/ziyuan/software/arknights-runtime/GE-Proton11-11-x86_64/files/bin/wine
fi
[[ -x "$WINE_BIN" ]] || { echo 'Existing Wine not found; no Wine will be installed.' >&2; exit 1; }
CACHE="$HOME/.cache/ai-usage-panel-build"
mkdir -p "$CACHE" dist/windows build/windows
# Dedicated marker also identifies the prefix for test cleanup.
mkdir -p "$WINEPREFIX"
touch "$WINEPREFIX/.ai-usage-panel-only"
"$WINE_BIN" wineboot -u
mkdir -p "$WINEPREFIX/drive_c/windows/Fonts"
for font in /usr/share/fonts/opentype/noto/NotoSansCJK-{Regular,Bold}.ttc; do
  [[ ! -f "$font" ]] || ln -sfn "$font" "$WINEPREFIX/drive_c/windows/Fonts/$(basename "$font")"
done
PY="$WINEPREFIX/drive_c/Python311/python.exe"
if [[ ! -f "$PY" ]]; then
  INSTALLER="$CACHE/python-3.11.9-amd64.exe"
  if [[ ! -f "$INSTALLER" ]]; then
    curl --fail --location --retry 3 --proxy "${BUILD_PROXY:-http://127.0.0.1:7890}" \
      https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe -o "$INSTALLER.part"
    mv "$INSTALLER.part" "$INSTALLER"
  fi
  "$WINE_BIN" "$INSTALLER" /quiet InstallAllUsers=0 'TargetDir=C:\Python311' \
    Include_pip=1 Include_tcltk=1 Include_test=0 Include_doc=0 Include_launcher=0 \
    InstallLauncherAllUsers=0 AssociateFiles=0 Shortcuts=0 PrependPath=0
fi
"$WINE_BIN" "$PY" -m pip install --disable-pip-version-check --proxy "${BUILD_PROXY:-http://127.0.0.1:7890}" 'pyinstaller==6.11.1'
"$WINE_BIN" "$PY" -m PyInstaller --noconfirm --clean --onefile --windowed \
  --name AIUsagePanel --icon "Z:$PWD/icons/windows.ico" --add-data "Z:$PWD/icons;icons" --distpath dist/windows \
  --workpath build/windows --specpath build usage_panel_win.py
python3 - <<'PY'
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import hashlib
p = Path('dist/windows/AIUsagePanel.exe')
assert p.read_bytes()[:2] == b'MZ', 'Not a Windows PE executable'
with ZipFile('dist/ai-usage-panel-windows.zip', 'w', ZIP_DEFLATED) as z:
    z.write(p, 'AIUsagePanel/AIUsagePanel.exe')
    z.write('WINDOWS.md', 'AIUsagePanel/README.txt')
Path('dist/windows/SHA256SUMS.txt').write_text(hashlib.sha256(p.read_bytes()).hexdigest()+'  AIUsagePanel.exe\n')
print('Built:', p, '\nPortable: dist/ai-usage-panel-windows.zip')
PY

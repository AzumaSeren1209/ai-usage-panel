#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --run ) ]]; then
    echo "用法：$0 [--run]" >&2
    exit 2
fi
for tool in /usr/bin/python3 dpkg-deb update-desktop-database; do
    command -v "$tool" >/dev/null || { echo "缺少依赖：$tool" >&2; exit 1; }
done
/usr/bin/python3 -m py_compile usage_panel.py codex_accounts.py build_install.py watch_and_run.py
/usr/bin/python3 -c 'import gi; gi.require_version("Gtk", "3.0"); from gi.repository import Gtk, GdkPixbuf'
exec /usr/bin/python3 build_install.py "$@"

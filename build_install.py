#!/usr/bin/python3
"""由 build_and_install.sh 调用：构建 Debian 包、用户安装和精确重启。"""
import argparse
import fcntl
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parent
HOME = Path.home()
APP = 'ai-usage-panel'
LOCAL = HOME / '.local'
TARGET = LOCAL / 'opt' / APP
CONFIG = Path(os.environ.get('XDG_CONFIG_HOME') or HOME / '.config') / APP / 'config.json'
STATE = Path(os.environ.get('XDG_STATE_HOME') or HOME / '.local/state') / APP


def desktop(exec_path):
    # Desktop Entry Exec quoting differs from shell quoting (including literal %).
    escaped = str(exec_path).replace('\\', '\\\\').replace('"', '\\"').replace('`', '\\`').replace('$', '\\$').replace('%', '%%')
    return f'''[Desktop Entry]
Type=Application
Name=AI 用量一览
Name[zh_CN]=AI 用量一览
GenericName=AI Usage Panel
Comment=查看 Codex 与 Antigravity 用量并管理账号
Exec="{escaped}"
Icon=ai-usage-panel
Terminal=false
Categories=Utility;
Keywords=AI;Codex;ChatGPT;Antigravity;用量;额度;
StartupNotify=true
StartupWMClass=ai-usage-panel
'''


def write(path, text, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name)
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(text)
            os.fchmod(f.fileno(), mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def launcher(app_dir):
    return '#!/bin/sh\nexport PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"\nexec /usr/bin/python3 ' + shlex.quote(str(app_dir / 'usage_panel.py')) + ' "$@"\n'


def panel_pids():
    """只匹配当前用户、Python 解释器的脚本参数，避免误杀含文件名的命令。"""
    scripts = {ROOT / 'usage_panel.py', TARGET / 'usage_panel.py', Path('/usr/lib/ai-usage-panel/usage_panel.py')}
    found = {}
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            args = (proc / 'cmdline').read_bytes().split(b'\0')
            if len(args) < 2 or not os.fsdecode(args[0]).split('/')[-1].startswith('python'):
                continue
            script = Path(os.fsdecode(args[1]))
            if not script.is_absolute():
                script = (proc / 'cwd').resolve() / script
            if script.resolve() in scripts:
                found[int(proc.name)] = (proc / 'stat').read_text().rsplit(')', 1)[1].split()[19]
        except (OSError, ValueError):
            continue
    return found


def restart():
    # 先验证图形会话，再关闭旧面板；不强杀未退出的进程。
    subprocess.run(['/usr/bin/python3', '-c', 'import gi; gi.require_version("Gtk","3.0"); from gi.repository import Gtk; import sys; sys.exit(0 if Gtk.init_check()[0] else 1)'], check=True)
    old = panel_pids()
    for pid, birth in old.items():
        try:
            # pidfd 将信号绑定到进程身份，规避 PID 被复用。
            fd = os.pidfd_open(pid)
            try:
                if panel_pids().get(pid) == birth:
                    signal.pidfd_send_signal(fd, signal.SIGTERM)
            finally:
                os.close(fd)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 10
    while any(panel_pids().get(pid) == birth for pid, birth in old.items()):
        if time.monotonic() > deadline:
            raise RuntimeError('旧面板未在 10 秒内退出，取消启动；未强制杀死进程')
        time.sleep(0.1)
    with (STATE / 'application.log').open('ab') as log:
        proc = subprocess.Popen([str(LOCAL / 'bin' / APP)], stdin=subprocess.DEVNULL,
                                stdout=log, stderr=log, cwd=HOME, start_new_session=True,
                                close_fds=True)
    time.sleep(1)
    if proc.poll() is not None:
        raise RuntimeError(f'新面板启动失败，请查看 {STATE / "application.log"}')
    write(STATE / 'application.pid', str(proc.pid) + '\n', 0o600)
    print(f'面板已启动，PID={proc.pid}，日志：{STATE / "application.log"}', flush=True)


def build(run=False):
    version = (ROOT / 'VERSION').read_text().strip()
    subprocess.run(['dpkg', '--validate-version', version], check=True)
    # 先检查完整图标，避免不完整安装。
    for name in ('codex.png', 'antigravity.png', 'ai-usage-panel.png'):
        if not (ROOT / 'icons' / name).is_file():
            raise RuntimeError(f'缺少图标：icons/{name}')
    with tempfile.TemporaryDirectory(prefix='ai-usage-build-') as tmp:
        pkg = Path(tmp) / 'package'
        appdir = pkg / 'usr/lib' / APP
        appdir.mkdir(parents=True)
        for name in ('usage_panel.py', 'codex_accounts.py', 'VERSION'):
            shutil.copy2(ROOT / name, appdir / name)
        shutil.copytree(ROOT / 'icons', appdir / 'icons')
        write(pkg / 'usr/bin' / APP, launcher(Path('/usr/lib') / APP), 0o755)
        entry = pkg / 'usr/share/applications' / (APP + '.desktop')
        write(entry, desktop('/usr/bin/' + APP))
        icon = pkg / 'usr/share/icons/hicolor/256x256/apps' / (APP + '.png')
        icon.parent.mkdir(parents=True)
        shutil.copy2(ROOT / 'icons/ai-usage-panel.png', icon)
        write(pkg / 'DEBIAN/control', f'''Package: {APP}
Version: {version}
Section: utils
Priority: optional
Architecture: all
Maintainer: AI Usage Panel Maintainers <maintainers@localhost>
Depends: python3 (>= 3.9), python3-gi, gir1.2-gtk-3.0, gir1.2-gdkpixbuf-2.0, desktop-file-utils
Description: AI usage panel for Codex and Antigravity
 GTK desktop dashboard with local account management.
''')
        if shutil.which('desktop-file-validate'):
            subprocess.run(['desktop-file-validate', str(entry)], check=True)
        # 不继承开发目录 umask 或源码可写权限。
        for path in pkg.rglob('*'):
            path.chmod(0o755 if path.is_dir() or path == pkg / 'usr/bin' / APP else 0o644)
        pkg.chmod(0o755)
        dist = ROOT / 'dist'
        dist.mkdir(exist_ok=True)
        deb = dist / f'{APP}_{version}_all.deb'
        pending = Path(tmp) / deb.name
        subprocess.run(['dpkg-deb', '--root-owner-group', '--build', str(pkg), str(pending)], check=True)
        shutil.copy2(pending, dist / ('.' + deb.name))
        os.replace(dist / ('.' + deb.name), deb)
        # 优先保留固定配置，其次迁移旧用户安装配置、源码配置。
        CONFIG.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        for legacy in (TARGET / 'config.json', ROOT / 'config.json'):
            if CONFIG.exists():
                break
            if legacy.is_file():
                try:
                    with legacy.open('rb') as src, CONFIG.open('xb') as dst:
                        os.fchmod(dst.fileno(), 0o600)
                        shutil.copyfileobj(src, dst)
                except FileExistsError:
                    pass
        TARGET.mkdir(parents=True, exist_ok=True)
        for name in ('usage_panel.py', 'codex_accounts.py', 'VERSION'):
            write(TARGET / name, (appdir / name).read_text())
        shutil.copytree(appdir / 'icons', TARGET / 'icons', dirs_exist_ok=True)
        write(LOCAL / 'bin' / APP, launcher(TARGET), 0o755)
        user_entry = LOCAL / 'share/applications' / (APP + '.desktop')
        write(user_entry, desktop(LOCAL / 'bin' / APP))
        user_icon = LOCAL / 'share/icons/hicolor/256x256/apps' / (APP + '.png')
        user_icon.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(icon, user_icon)
        write(HOME / '桌面/AI用量一览.desktop', user_entry.read_text(), 0o755)
        if shutil.which('gio'):
            subprocess.run(['gio', 'set', str(HOME / '桌面/AI用量一览.desktop'), 'metadata::trusted', 'true'], check=False, capture_output=True)
        if shutil.which('desktop-file-validate'):
            subprocess.run(['desktop-file-validate', str(user_entry)], check=True)
        subprocess.run(['update-desktop-database', str(user_entry.parent)], check=True)
        if shutil.which('gtk-update-icon-cache'):
            subprocess.run(['gtk-update-icon-cache', '-f', '-t', str(LOCAL / 'share/icons/hicolor')], check=True)
        print(f'已生成：{deb}\n已安装：{TARGET}\n配置：{CONFIG}', flush=True)
    if run:
        restart()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true')
    args = parser.parse_args()
    STATE.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (STATE / 'build.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        build(args.run)


if __name__ == '__main__':
    main()

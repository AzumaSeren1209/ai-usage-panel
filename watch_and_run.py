#!/usr/bin/env python3
"""纯 Python 轮询源码内容；防抖后串行执行打包安装与重启。Ctrl+C 停止监听。"""
import argparse
import hashlib
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parent
SOURCES = ('usage_panel.py', 'codex_accounts.py', 'build_and_install.sh',
           'build_install.py', 'watch_and_run.py', 'VERSION')


def snapshot(root):
    paths = [root / name for name in SOURCES]
    if (root / 'icons').is_dir():
        paths.extend(p for p in (root / 'icons').rglob('*') if p.is_file())
    result = {}
    for path in paths:
        try:
            result[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
        except FileNotFoundError:
            result[str(path.relative_to(root))] = None
    return result


def rebuild(root):
    print('源码已更新，开始打包、安装并重启…', flush=True)
    try:
        result = subprocess.run([str(root / 'build_and_install.sh'), '--run'], cwd=root)
    except OSError as exc:
        print(f'无法执行打包脚本：{exc}；继续监听。', flush=True)
        return False
    if result.returncode:
        print(f'打包失败（退出码 {result.returncode}）；语法检查失败时旧应用保持运行。继续监听。', flush=True)
        return False
    print('打包与重启完成，继续监听。', flush=True)
    return True


def watch(root=ROOT, initial=True, debounce=0.5, interval=0.2):
    previous = snapshot(root)
    if initial:
        rebuild(root)
    changed_at = None
    print(f'监听：{root}（防抖 {debounce:g} 秒；Ctrl+C 退出）', flush=True)
    while True:
        current = snapshot(root)
        now = time.monotonic()
        if current != previous:
            previous = current
            changed_at = now
        if changed_at is not None and now - changed_at >= debounce:
            # 构建期间的修改将在下轮检测到，不丢失；单个 watcher 不并发构建。
            changed_at = None
            rebuild(root)
        time.sleep(interval)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--no-initial', action='store_true', help='跳过启动时的首次打包运行')
    parser.add_argument('--debounce', type=float, default=0.5)
    parser.add_argument('--interval', type=float, default=0.2)
    args = parser.parse_args()
    if args.debounce <= 0 or args.interval <= 0:
        parser.error('debounce 与 interval 必须大于零')
    try:
        watch(initial=not args.no_initial, debounce=args.debounce, interval=args.interval)
    except KeyboardInterrupt:
        print('\n已停止监听。', flush=True)


if __name__ == '__main__':
    main()

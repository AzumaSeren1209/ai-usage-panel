"""隔离验证 watcher：不调用真实安装、不关闭桌面应用。"""
import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

import watch_and_run as watcher


class WatchTests(unittest.TestCase):
    def test_content_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'icons').mkdir()
            original = watcher.snapshot(root)
            (root / 'config.json').write_text('{}')
            (root / 'dist').mkdir()
            (root / 'dist/output.deb').write_text('ignored')
            self.assertEqual(original, watcher.snapshot(root))
            icon = root / 'icons/new.png'
            icon.write_bytes(b'a')
            added = watcher.snapshot(root)
            self.assertNotEqual(original, added)
            icon.write_bytes(b'b')
            self.assertNotEqual(added, watcher.snapshot(root))
            icon.unlink()
            self.assertEqual(original, watcher.snapshot(root))

    def test_debounce_failure_recovery_and_no_initial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / 'build_and_install.sh'
            script.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> calls\ntest ! -f fail\n')
            script.chmod(0o755)
            (root / 'usage_panel.py').write_text('start')
            proc = subprocess.Popen(['/usr/bin/python3', '-u', '-c',
                'import watch_and_run as w; from pathlib import Path; '
                f'w.watch(Path({str(root)!r}), initial=False, debounce=0.15, interval=0.02)'],
                cwd=watcher.ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            def calls():
                path = root / 'calls'
                return path.read_text().splitlines() if path.exists() else []
            def wait_count(count):
                deadline = time.monotonic() + 5
                while len(calls()) < count and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(calls(), ['--run'] * count)
            try:
                self.assertIn('监听', proc.stdout.readline())
                time.sleep(0.2)
                self.assertEqual(calls(), [])
                (root / 'fail').touch()
                for i in range(4):
                    (root / 'usage_panel.py').write_text(str(i))
                    time.sleep(0.03)
                wait_count(1)
                time.sleep(0.25)
                self.assertEqual(len(calls()), 1)
                (root / 'fail').unlink()
                (root / 'codex_accounts.py').write_text('fixed')
                wait_count(2)
                time.sleep(0.1)
                self.assertIsNone(proc.poll())
            finally:
                proc.terminate()
                out, _ = proc.communicate(timeout=5)
            self.assertIn('打包失败', out)
            self.assertIn('打包与重启完成', out)

    def test_initial_build(self):
        # 使用独立子进程实测启动即构建。
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / 'build_and_install.sh'
            script.write_text('#!/bin/sh\ntouch called\n')
            script.chmod(0o755)
            proc = subprocess.Popen(['/usr/bin/python3', '-c',
                'import watch_and_run as w; from pathlib import Path; '
                f'w.watch(Path({str(root)!r}), interval=0.02)'],
                cwd=watcher.ROOT, stdout=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 5
                while not (root / 'called').exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue((root / 'called').exists())
            finally:
                proc.terminate()
                proc.wait(timeout=5)


if __name__ == '__main__':
    unittest.main()

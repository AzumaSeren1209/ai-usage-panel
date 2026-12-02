"""Codex（ChatGPT 登录）多账号管理。

原理：Codex 以 ~/.codex/auth.json 保存当前登录凭据。本模块把每个账号的 auth.json
另存在 ~/.codex/accounts/<account_id>.json（权限 600），切换时用目标账号文件原子替换
~/.codex/auth.json。添加账号时在独立的临时 CODEX_HOME 中运行官方 `codex login`，
不影响当前正在使用的登录。额度通过官方 `codex app-server` 的 account/rateLimits/read 读取。

注意：刷新令牌会轮换，因此每次刷新/切换前都会把当前 auth.json 回写到对应账号文件，
避免保存的副本过期。正在运行的 Codex 进程在内存中持有旧凭据，需要重启才会使用新账号。
"""
import base64
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time

IS_WINDOWS = os.name == "nt"
HOME = os.environ.get("USERPROFILE", os.path.expanduser("~")) if IS_WINDOWS else os.path.expanduser("~")
CODEX_HOME = os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")
AUTH_PATH = os.path.join(CODEX_HOME, "auth.json")
ACCOUNTS_DIR = os.path.join(CODEX_HOME, "accounts")
DEFAULT_CODEX_BIN = "/usr/lib/chatgpt/resources/codex"
APP_MAIN = "/usr/lib/chatgpt/ChatGPT"
APP_LAUNCHER = os.path.join(HOME, ".local", "bin", "chatgpt")
LAST_ERROR = None


def codex_bin():
    if IS_WINDOWS:
        return shutil.which("codex.exe") or shutil.which("codex.cmd") or shutil.which("codex")
    if os.path.exists(DEFAULT_CODEX_BIN):
        return DEFAULT_CODEX_BIN
    return shutil.which("codex") or DEFAULT_CODEX_BIN


def proxy_env(proxy=None):
    env = dict(os.environ)
    if proxy and not env.get("HTTPS_PROXY") and not env.get("https_proxy"):
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            env[k] = proxy
        env.setdefault("NO_PROXY", "localhost,127.0.0.1,::1")
        env.setdefault("no_proxy", env["NO_PROXY"])
    return env


# ---------------- 凭据文件 ----------------
def describe(auth):
    """从 auth.json 内容中本地解码账号信息（不外发）。"""
    info = {"account_id": None, "email": None, "plan": None, "until": None}
    try:
        tokens = auth.get("tokens") or {}
        info["account_id"] = tokens.get("account_id")
        part = tokens["id_token"].split(".")[1]
        part += "=" * (-len(part) % 4)
        claims = json.loads(base64.urlsafe_b64decode(part))
        a = claims.get("https://api.openai.com/auth", {})
        info["email"] = claims.get("email")
        info["plan"] = a.get("chatgpt_plan_type")
        info["until"] = a.get("chatgpt_subscription_active_until")
        info["account_id"] = info["account_id"] or a.get("chatgpt_account_id")
    except Exception:
        pass
    return info


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _atomic_write(path, data):
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    try:
        if not IS_WINDOWS:
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _key(info):
    # 同一 ChatGPT 工作区下不同邮箱可能共享 account_id，因此用 account_id + 邮箱区分
    raw = f"{info.get('account_id') or 'unknown'}__{info.get('email') or 'unknown'}"
    return "".join(c if c.isalnum() or c in "-_@." else "_" for c in raw)


def current():
    auth = _read(AUTH_PATH)
    if not auth or not auth.get("tokens"):
        return None, None
    info = describe(auth)
    info["key"] = _key(info)
    return auth, info


def sync_current():
    """把当前 auth.json 回写到账号库（保持刷新令牌最新），返回当前账号信息。"""
    auth, info = current()
    if not auth:
        return None
    path = os.path.join(ACCOUNTS_DIR, info["key"] + ".json")
    if _read(path) != auth:
        _atomic_write(path, auth)
    return info


def list_accounts():
    out = []
    if not os.path.isdir(ACCOUNTS_DIR):
        return out
    for name in sorted(os.listdir(ACCOUNTS_DIR)):
        if not name.endswith(".json") or name.startswith("."):
            continue
        auth = _read(os.path.join(ACCOUNTS_DIR, name))
        if not auth:
            continue
        info = describe(auth)
        info["key"] = name[:-5]
        out.append(info)
    return out


def remove_account(key):
    path = os.path.join(ACCOUNTS_DIR, key + ".json")
    if os.path.exists(path):
        os.unlink(path)


def write_active(key):
    auth = _read(os.path.join(ACCOUNTS_DIR, key + ".json"))
    if not auth:
        raise RuntimeError("账号文件不存在或已损坏")
    _atomic_write(AUTH_PATH, auth)


# ---------------- Codex 桌面应用 ----------------
def app_main_pids():
    if IS_WINDOWS:
        return []  # Windows desktop processes are not managed by this panel.
    try:
        out = subprocess.run(["pgrep", "-a", "-f", "^" + APP_MAIN], capture_output=True, text=True).stdout
    except Exception:
        return []
    pids = []
    for line in out.splitlines():
        pid, _, cmd = line.partition(" ")
        if "--type=" not in cmd:
            pids.append(int(pid))
    return pids


def stop_app(timeout=15):
    pids = app_main_pids()
    for p in pids:
        try:
            os.kill(p, signal.SIGTERM)
        except ProcessLookupError:
            pass
    end = time.time() + timeout
    while time.time() < end and app_main_pids():
        time.sleep(0.5)
    return not app_main_pids()


def start_app():
    if IS_WINDOWS:
        return
    launcher = APP_LAUNCHER if os.path.exists(APP_LAUNCHER) else "/usr/bin/chatgpt"
    subprocess.Popen([launcher], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, cwd=HOME)


def switch(key, restart_app=False):
    """切换到指定账号。restart_app=True 时先关闭 Codex 桌面应用，写入后再启动。"""
    was_running = bool(app_main_pids())
    if restart_app and was_running:
        if not stop_app():
            raise RuntimeError("Codex 应用未能在 15 秒内退出，已取消切换")
    sync_current()  # 应用退出后再回写，确保拿到最新刷新令牌
    write_active(key)
    _, info = current()
    if not info or info["key"] != key:
        raise RuntimeError("写入后校验失败")
    if restart_app and was_running:
        start_app()
    return info


# ---------------- 登录新账号 ----------------
class Login:
    """在临时 CODEX_HOME 中运行 `codex login`，完成后存入账号库。"""

    def __init__(self, proxy=None):
        binary = codex_bin()
        if not binary or not (os.path.isfile(binary) or shutil.which(binary)):
            raise RuntimeError("未找到 Codex CLI，请先安装 codex 并加入 PATH")
        os.makedirs(ACCOUNTS_DIR, mode=0o700, exist_ok=True)
        self.home = tempfile.mkdtemp(prefix=".login-", dir=ACCOUNTS_DIR)
        env = proxy_env(proxy)
        env["CODEX_HOME"] = self.home
        self.proc = subprocess.Popen(
            [binary, "login", "-c", 'cli_auth_credentials_store="file"'],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", env=env, cwd=HOME,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if IS_WINDOWS else {}))
        self.url = None

    def lines(self):
        for line in self.proc.stdout:
            if self.url is None and "https://" in line:
                self.url = line[line.index("https://"):].split()[0]
            yield line

    def finish(self):
        """等待登录结束；成功返回新账号信息。"""
        self.proc.wait()
        try:
            auth = _read(os.path.join(self.home, "auth.json"))
            if not auth or not auth.get("tokens"):
                return None
            info = describe(auth)
            info["key"] = _key(info)
            _atomic_write(os.path.join(ACCOUNTS_DIR, info["key"] + ".json"), auth)
            return info
        finally:
            shutil.rmtree(self.home, ignore_errors=True)

    def cancel(self):
        if self.proc.poll() is None:
            self.proc.terminate()


# ---------------- 实时额度 ----------------
def live_status(proxy=None, timeout=25):
    """通过官方 app-server 读取当前账号与额度；失败返回 None。"""
    binary = codex_bin()
    if not binary:
        return None
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"clientInfo": {"name": "usage_panel", "version": "0.2"}}},
        {"jsonrpc": "2.0", "method": "initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "account/read", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "account/rateLimits/read"},
    ]
    try:
        p = subprocess.Popen([binary, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, env=proxy_env(proxy), cwd=HOME,
                             encoding="utf-8", errors="replace",
                             **({"creationflags": subprocess.CREATE_NO_WINDOW} if IS_WINDOWS else {}))
    except Exception:
        return None
    res = {}
    import queue
    import threading
    q = queue.Queue()

    def reader():
        for line in p.stdout:
            q.put(line)
        q.put(None)

    threading.Thread(target=reader, daemon=True).start()
    try:
        for m in msgs:
            p.stdin.write(json.dumps(m) + "\n")
        p.stdin.flush()
        end = time.time() + timeout
        while time.time() < end and not (2 in res and 3 in res):
            try:
                line = q.get(timeout=max(0.1, end - time.time()))
            except queue.Empty:
                break
            if line is None:
                break
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if obj.get("id") in (2, 3):
                res[obj["id"]] = obj.get("result") or {"error": obj.get("error")}
    finally:
        try:
            p.stdin.close()
        except Exception:
            pass
        p.terminate()
        try:
            p.wait(5)
        except Exception:
            p.kill()
    if 3 not in res or not res[3].get("rateLimits"):
        global LAST_ERROR
        LAST_ERROR = (res.get(3) or {}).get("error") or ("超时" if 3 not in res else "无额度数据")
        return None
    acc = (res.get(2) or {}).get("account") or {}
    return {"email": acc.get("email"), "plan": acc.get("planType"), "rate_limits": res[3]["rateLimits"]}

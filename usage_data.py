"""GTK-free usage readers for the Windows frontend (same read-only CLI protocol)."""
import glob
import json
import os
import shutil
import subprocess
import time
from datetime import datetime
import codex_accounts as ca
HOME = ca.HOME


def fmt_local(ts):
    if ts is None or ts < 946684800:
        return "—"
    return datetime.fromtimestamp(ts).astimezone().strftime("%m-%d %H:%M")


def fmt_left(ts):
    if ts is None or ts < 946684800:
        return "未开始计时"
    s = int(ts - time.time())
    if s <= 0:
        return "已重置"
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m = s // 60
    if d:
        return f"{d}天{h}小时后重置"
    if h:
        return f"{h}小时{m}分后重置"
    return f"{m}分钟后重置"


def fmt_err(err, limit=60):
    if isinstance(err, dict):
        err = err.get("message") or str(err)
    s = str(err or "未知错误").replace("\n", " ").strip()
    return s if len(s) <= limit else s[:limit] + "…"


def find_key(obj, key):
    if isinstance(obj, dict):
        if key in obj and isinstance(obj[key], dict):
            return obj[key]
        for v in obj.values():
            r = find_key(v, key)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = find_key(v, key)
            if r:
                return r
    return None


def session_limits():
    """回退方案：最近一次 Codex 会话记录中的 rate_limits（可能属于切换前的账号）。"""
    files = glob.glob(os.path.join(ca.CODEX_HOME, "sessions", "**", "*.jsonl"), recursive=True)
    files.sort(key=os.path.getmtime, reverse=True)
    for path in files[:15]:
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 4_000_000))
                lines = f.read().decode("utf-8", "ignore").splitlines()
        except Exception:
            continue
        for line in reversed(lines):
            if '"rate_limits"' not in line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            rl = find_key(obj, "rate_limits")
            if rl and rl.get("primary"):
                ts = obj.get("timestamp")
                try:
                    ts = datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
                except Exception:
                    ts = None
                return rl, ts
    return None, None


def codex_data(proxy):
    info = ca.sync_current() or {}
    out = {"account": info, "accounts": ca.list_accounts(), "buckets": [], "updated": None,
           "source": None, "error": None}
    live = ca.live_status(proxy) or ca.live_status(proxy)  # 偶发失败时重试一次
    if live:
        rl = live["rate_limits"]
        info["plan"] = live.get("plan") or info.get("plan")
        info["email"] = live.get("email") or info.get("email")
        out["source"], out["updated"] = "live", time.time()
        pairs = [(rl.get(k) or {}) for k in ("primary", "secondary")]
        norm = [(b.get("usedPercent"), b.get("resetsAt")) for b in pairs]
    else:
        rl, ts = session_limits()
        if not rl:
            out["error"] = "未获取额度：请安装 Codex CLI 或在本机运行一次 Codex 会话"
            return out
        out["source"], out["updated"] = "session", ts
        norm = [((rl.get(k) or {}).get("used_percent"), (rl.get(k) or {}).get("resets_at"))
                for k in ("primary", "secondary")]
    for (used, reset), label in zip(norm, ("5 小时额度", "每周额度")):
        if used is None:
            continue
        used = float(used)
        if reset and reset < time.time():
            used = 0.0  # 窗口已过，额度已重置
        out["buckets"].append({"label": label, "remaining": max(0.0, 100 - used) / 100, "reset": reset})
    # 账号库中当前账号的套餐以实时结果为准
    for a in out["accounts"]:
        if a["key"] == info.get("key") and info.get("plan"):
            a["plan"] = info["plan"]
    return out


def _agy_json(args, env, timeout):
    agy = shutil.which("agy.exe") or shutil.which("agy") or shutil.which("agy.cmd")
    if not agy:
        local = os.path.join(HOME, ".local", "bin", "agy")
        agy = local if os.path.isfile(local) and os.name != "nt" else None
    if not agy:
        raise RuntimeError("未找到 agy CLI，请安装后加入 PATH")
    p = subprocess.run([agy, "-p", *args, "--output-format", "json"], capture_output=True,
                       text=True, timeout=timeout, cwd=HOME, env=env,
                       **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))
    lines = p.stdout.strip().splitlines()
    return json.loads(lines[-1]) if lines else {}


def antigravity_data(proxy):
    out = {"groups": [], "credits": None, "error": None}
    env = ca.proxy_env(proxy)
    try:
        data = _agy_json(["/usage"], env, 60)
        if data.get("command", {}).get("name") != "usage":
            raise RuntimeError("agy 未返回 /usage 结果")
        for g in data["command"]["data"].get("groups", []):
            buckets = []
            for b in g.get("buckets", []):
                label = {"5h": "5 小时额度", "weekly": "每周额度"}.get(b.get("window"), b.get("name"))
                reset = None
                if b.get("reset_time"):
                    reset = datetime.fromisoformat(b["reset_time"].replace("Z", "+00:00")).timestamp()
                buckets.append({"label": label, "remaining": float(b.get("remaining_fraction") or 0),
                                "reset": reset, "window": b.get("window")})
            buckets.sort(key=lambda x: 0 if x["window"] == "5h" else 1)
            out["groups"].append({"name": g.get("name"), "buckets": buckets})
    except Exception as e:
        out["error"] = f"读取失败：{e}"
    try:
        d = _agy_json(["/credits"], env, 40)
        if d.get("command", {}).get("name") == "credits":
            out["credits"] = d["command"]["data"].get("remaining_credits")
    except Exception:
        pass
    return out

#!/usr/bin/env python3
"""Codex（ChatGPT 登录）与 Antigravity 用量一览面板（GTK3）。

数据来源（均为本机官方客户端提供的接口）：
- Codex：官方 `codex app-server` 的 account/read 与 account/rateLimits/read（实时，
  primary=5 小时窗口，secondary=每周窗口）；失败时回退到 ~/.codex/sessions 最近会话记录。
  支持多账号切换，见 codex_accounts.py。
- Antigravity：官方 CLI 只读命令 `agy -p /usage --output-format json` 与 `/credits`，
  不发起模型对话、不消耗额度。CLI 不提供套餐档位，可在 config.json 中手动填写。
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GLib, Gtk, Gdk, GdkPixbuf, Pango  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import codex_accounts as ca  # noqa: E402

HOME = os.path.expanduser("~")
APP_ID = "ai-usage-panel"
CONFIG_PATH = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"),
                           APP_ID, "config.json")
DEFAULT_CONFIG = {
    "refresh_seconds": 120,
    "antigravity_plan": "",  # 例如 "Google AI Pro"；CLI 不提供，需手动填写
    "keep_above": False,
    "proxy": "http://127.0.0.1:7890",  # 从桌面启动时没有终端代理变量，子进程使用此代理；留空则不设置
}
ICONS = {
    "codex": [os.path.join(HERE, "icons", "codex.png"), "/usr/share/pixmaps/chatgpt.png"],
    "antigravity": [os.path.join(HERE, "icons", "antigravity.png"), "/opt/antigravity/icon.png"],
}


def load_config():
    os.makedirs(os.path.dirname(CONFIG_PATH), mode=0o700, exist_ok=True)
    # 独占创建：已有配置（包括格式错误的配置）绝不被首次迁移覆盖。
    legacy = os.path.join(HERE, "config.json")
    if not os.path.exists(CONFIG_PATH) and os.path.isfile(legacy):
        try:
            with open(legacy, "rb") as src, open(CONFIG_PATH, "xb") as dst:
                os.chmod(CONFIG_PATH, 0o600)
                shutil.copyfileobj(src, dst)
        except FileExistsError:
            pass
    cfg = dict(DEFAULT_CONFIG)
    user = {}
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            user = json.load(f)
    except FileNotFoundError:
        pass
    except Exception:
        return cfg  # 配置文件格式错误时不覆盖用户文件
    cfg.update(user)
    if any(k not in user for k in DEFAULT_CONFIG):  # 补齐新增配置项
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    return cfg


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


# ---------------- Codex ----------------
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
            out["error"] = "无法读取额度（app-server 失败且无会话记录）"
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


# ---------------- Antigravity ----------------
def _agy_json(args, env, timeout):
    agy = os.path.join(HOME, ".local", "bin", "agy")
    p = subprocess.run([agy, "-p", *args, "--output-format", "json"], capture_output=True,
                       text=True, timeout=timeout, cwd=HOME, env=env)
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


# ---------------- UI ----------------
CSS = b"""
/* GTK3 paints the window background below the separate CSD titlebar.
 * Rounding its top corners leaves holes at the titlebar/content seam. */
window.usage-panel,
window.usage-panel:backdrop {
    background: #1e1f24;
    border-radius: 0 0 12px 12px;
    border: none;
    padding: 0;
    box-shadow: none;
}
window.usage-panel decoration,
window.usage-panel decoration:backdrop {
    background: #1e1f24;
    border-radius: 12px;
    border: none;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
}
window.usage-panel headerbar.panel-header,
window.usage-panel headerbar.panel-header:backdrop {
    background: #1e1f24;
    border: none;
    border-radius: 12px 12px 0 0;
    box-shadow: none;
    text-shadow: none;
    min-height: 44px;
    padding: 0 12px;
    margin: 0;
    transition: none;
}
/* Keep focus changes from animating inherited theme highlights. */
window.usage-panel,
window.usage-panel decoration { transition: none; }
window.usage-panel.maximized,
window.usage-panel.maximized:backdrop,
window.usage-panel.maximized decoration,
window.usage-panel.maximized decoration:backdrop,
window.usage-panel.maximized headerbar.panel-header,
window.usage-panel.maximized headerbar.panel-header:backdrop {
    border-radius: 0;
    box-shadow: none;
}
headerbar .window-title { color: #ffffff; font-size: 14px; font-weight: bold; }
button.traffic-light {
    min-width: 14px; min-height: 14px; padding: 0;
    border-radius: 50%; border: 1px solid rgba(0, 0, 0, 0.16);
    box-shadow: none; text-shadow: none; color: transparent;
}
button.traffic-light label { font-size: 11px; font-weight: bold; }
button.traffic-light.close { background: #ff5f57; }
button.traffic-light.minimize { background: #febc2e; }
button.traffic-light.maximize { background: #28c840; }
button.traffic-light:hover { color: rgba(0, 0, 0, 0.75); }
button.traffic-light:active { box-shadow: inset 0 0 0 12px rgba(0, 0, 0, 0.16); }
button.pin-button {
    min-width: 26px; min-height: 26px; padding: 0;
    background: transparent; color: #9a9ca5;
    border: 1px solid transparent; border-radius: 7px;
    box-shadow: none; text-shadow: none;
}
button.pin-button:hover { background: #30323a; color: #ffffff; }
button.pin-button:checked {
    background: #35465e; color: #a9ceff; border-color: #57749b;
}
.title { color: #e8e8ea; font-weight: bold; font-size: 15px; }
.sub { color: #9a9ca5; font-size: 11px; }
.plan { color: #1e1f24; background-color: #8ab4f8; border-radius: 8px; padding: 1px 8px; font-weight: bold; font-size: 11px; }
.card { background-color: #2a2c33; border-radius: 10px; padding: 10px; }
.label { color: #d0d1d6; font-size: 12px; }
.pct { color: #ffffff; font-weight: bold; font-size: 12px; }
.group { color: #c3c6ff; font-size: 12px; font-weight: bold; }
.err { color: #f28b82; font-size: 11px; }
.ok-msg { color: #81c995; font-size: 11px; }
progressbar trough { min-height: 8px; border-radius: 4px; background-color: #3a3d46; }
progressbar progress { min-height: 8px; border-radius: 4px; }
progressbar.ok progress { background-color: #81c995; }
progressbar.mid progress { background-color: #fdd663; }
progressbar.low progress { background-color: #f28b82; }
/* Explicit classes keep these rules away from titlebar controls and dialogs. */
button.panel-control,
combobox.account-combo button {
    background: #32353f;
    color: #e8e8ea;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 7px;
    min-height: 28px;
    min-width: 0;
    padding: 1px 8px;
    box-shadow: none;
    text-shadow: none;
    -gtk-icon-shadow: none;
    outline-style: none;
    transition: none;
}
button.refresh-control { background: #2a2c33; }
combobox.account-combo button { background: #24262d; }
button.panel-control:hover,
combobox.account-combo button:hover {
    background: #3d414d;
    border-color: rgba(138, 180, 248, 0.48);
    color: #ffffff;
}
button.panel-control:active,
combobox.account-combo button:active,
combobox.account-combo button:checked {
    background: #29394f;
    border-color: #6d91c6;
    color: #e5efff;
}
button.panel-control:focus,
combobox.account-combo button:focus { border-color: #8ab4f8; }
button.switch-control {
    background: #35465e;
    border-color: #506b91;
    color: #cfe1ff;
}
button.switch-control:hover { background: #415a7b; border-color: #8ab4f8; }
button.switch-control:active { background: #2c3c54; border-color: #8ab4f8; }
button.remove-control:hover {
    background: #483437;
    border-color: rgba(242, 139, 130, 0.55);
    color: #f28b82;
}
button.remove-control:active {
    background: #533537;
    border-color: #f28b82;
    color: #ffb4ad;
}
button.panel-control:backdrop,
combobox.account-combo button:backdrop {
    background: #2a2c33;
    border-color: rgba(255, 255, 255, 0.07);
    color: #b0b3bd;
}
button.switch-control:backdrop { background: #303d50; color: #b4c8e6; }
button.panel-control:disabled,
button.panel-control:disabled:backdrop,
combobox.account-combo button:disabled,
combobox.account-combo button:disabled:backdrop {
    background: #292b32;
    border-color: rgba(255, 255, 255, 0.04);
    color: #737782;
}
combobox.account-combo arrow { color: #a9b9d1; min-width: 12px; min-height: 12px; }
combobox.account-combo button:disabled arrow { color: #737782; }
/* GtkComboBox creates a separate GtkTreeMenu; tag the actual popup as well. */
menu.account-menu,
menu.account-menu:backdrop {
    background: #2a2c33;
    color: #e8e8ea;
    border: 1px solid #484d5a;
    border-radius: 7px;
    padding: 4px;
    box-shadow: none;
    text-shadow: none;
}
menu.account-menu menuitem {
    background: transparent;
    color: #e8e8ea;
    border: none;
    border-radius: 4px;
    min-height: 28px;
    padding: 2px 8px;
    text-shadow: none;
}
menu.account-menu menuitem:hover,
menu.account-menu menuitem:selected {
    background: #35465e;
    color: #e5efff;
}
menu.account-menu menuitem:disabled { color: #737782; }
menu.account-menu arrow { background: #2a2c33; color: #8ab4f8; }
button { padding: 2px 8px; }
"""


def lbl(text, cls, xalign=0.0, wrap=None):
    w = Gtk.Label(label=text, xalign=xalign)
    w.get_style_context().add_class(cls)
    if wrap is None:
        wrap = cls in ("err", "ok-msg", "sub")
    if wrap:
        w.set_line_wrap(True)
        w.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        w.set_max_width_chars(40)
    return w


def icon(name, size=22):
    for path in ICONS[name]:
        if os.path.exists(path):
            try:
                return Gtk.Image.new_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_scale(path, size, size, True))
            except Exception:
                pass
    return Gtk.Image.new_from_icon_name("image-missing", Gtk.IconSize.LARGE_TOOLBAR)


def bucket_row(b):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
    top = Gtk.Box(spacing=6)
    top.pack_start(lbl(b["label"], "label"), False, False, 0)
    top.pack_end(lbl(f"剩余 {b['remaining'] * 100:.0f}%", "pct", 1.0), False, False, 0)
    box.pack_start(top, False, False, 0)
    bar = Gtk.ProgressBar()
    bar.set_fraction(max(0.0, min(1.0, b["remaining"])))
    r = b["remaining"]
    bar.get_style_context().add_class("ok" if r >= 0.5 else "mid" if r >= 0.2 else "low")
    box.pack_start(bar, False, False, 0)
    box.pack_start(lbl(f"重置：{fmt_local(b['reset'])}　{fmt_left(b['reset'])}", "sub"), False, False, 0)
    return box


def account_text(a):
    plan = (a.get("plan") or "?").capitalize()
    return f"{a.get('email') or a['key']} · {plan}"


class Panel(Gtk.Window):
    def __init__(self):
        super().__init__(title="AI 用量一览")
        self.cfg = load_config()
        self.set_default_size(380, -1)
        self.get_style_context().add_class("usage-panel")
        self.set_keep_above(bool(self.cfg.get("keep_above")))
        icon_path = os.path.join(HERE, "icons", "ai-usage-panel.png")
        if os.path.exists(icon_path):
            self.set_icon_from_file(icon_path)
        prov = Gtk.CssProvider()
        prov.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), prov,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._build_titlebar()
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        outer.set_border_width(12)
        self.add(outer)
        head = Gtk.Box(spacing=6)
        self.status = lbl("", "sub", 1.0, wrap=False)
        self.refresh_btn = Gtk.Button(label="刷新")
        self.refresh_btn.get_style_context().add_class("panel-control")
        self.refresh_btn.get_style_context().add_class("refresh-control")
        self.refresh_btn.connect("clicked", lambda *_: self.refresh())
        head.pack_end(self.refresh_btn, False, False, 0)
        head.pack_end(self.status, True, True, 0)
        outer.pack_start(head, False, False, 0)

        # Codex 卡片：固定的标题与账号控件 + 可重建的额度区
        gcard = self._card(outer)
        h = Gtk.Box(spacing=8)
        h.pack_start(icon("codex"), False, False, 0)
        h.pack_start(lbl("Codex", "title"), False, False, 0)
        self.gpt_plan = lbl("…", "plan")
        h.pack_start(self.gpt_plan, False, False, 0)
        gcard.pack_start(h, False, False, 0)
        self.gpt_sub = lbl("", "sub")
        gcard.pack_start(self.gpt_sub, False, False, 0)
        row = Gtk.Box(spacing=6)
        self.combo = Gtk.ComboBoxText()
        self.combo.get_style_context().add_class("account-combo")
        self.combo.connect("notify::popup-shown", self._style_account_menu)
        self._style_account_menu()
        self.combo.set_hexpand(True)
        self.combo.set_size_request(140, -1)
        for cell in self.combo.get_cells():
            cell.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
            cell.set_property("max-width-chars", 22)
        row.pack_start(self.combo, True, True, 0)
        self.switch_btn = Gtk.Button(label="切换")
        self.switch_btn.get_style_context().add_class("panel-control")
        self.switch_btn.get_style_context().add_class("switch-control")
        self.switch_btn.connect("clicked", self.on_switch)
        row.pack_start(self.switch_btn, False, False, 0)
        self.add_btn = Gtk.Button(label="添加")
        self.add_btn.get_style_context().add_class("panel-control")
        self.add_btn.connect("clicked", self.on_add)
        row.pack_start(self.add_btn, False, False, 0)
        self.rm_btn = Gtk.Button(label="移除")
        self.rm_btn.get_style_context().add_class("panel-control")
        self.rm_btn.get_style_context().add_class("remove-control")
        self.rm_btn.connect("clicked", self.on_remove)
        row.pack_start(self.rm_btn, False, False, 0)
        gcard.pack_start(row, False, False, 0)
        self.gpt_msg = lbl("", "ok-msg")
        gcard.pack_start(self.gpt_msg, False, False, 0)
        self.gpt_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        gcard.pack_start(self.gpt_box, False, False, 0)

        # Antigravity 卡片
        acard = self._card(outer)
        h = Gtk.Box(spacing=8)
        h.pack_start(icon("antigravity"), False, False, 0)
        h.pack_start(lbl("Antigravity", "title"), False, False, 0)
        self.agy_plan = lbl("…", "plan")
        h.pack_start(self.agy_plan, False, False, 0)
        acard.pack_start(h, False, False, 0)
        self.agy_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        acard.pack_start(self.agy_box, False, False, 0)

        self.accounts = []
        self.active_key = None
        self.busy = False
        self.refresh()
        GLib.timeout_add_seconds(int(self.cfg.get("refresh_seconds", 120)), self._tick)

    # ---------- 基础 ----------
    def _build_titlebar(self):
        # GTK 客户端装饰替代系统标题栏，同时保留拖动、双击最大化和边缘缩放。
        header = Gtk.HeaderBar()
        header.set_show_close_button(False)
        header.get_style_context().add_class("panel-header")
        header.set_custom_title(lbl("AI 用量一览", "window-title", 0.5, wrap=False))
        controls = Gtk.Box(spacing=8)
        for symbol, style, tooltip, callback in (
            ("×", "close", "关闭", lambda *_: self.close()),
            ("−", "minimize", "最小化", lambda *_: self.iconify()),
            ("+", "maximize", "最大化 / 还原", self._toggle_maximize),
        ):
            button = Gtk.Button(label=symbol)
            button.set_valign(Gtk.Align.CENTER)
            button.get_style_context().add_class("traffic-light")
            button.get_style_context().add_class(style)
            button.set_tooltip_text(tooltip)
            button.get_accessible().set_name(tooltip)
            button.connect("clicked", callback)
            controls.pack_start(button, False, False, 0)
        self.pin_btn = Gtk.ToggleButton()
        self.pin_btn.set_valign(Gtk.Align.CENTER)
        self.pin_btn.set_margin_start(6)
        self.pin_btn.get_style_context().add_class("pin-button")
        self.pin_btn.set_image(Gtk.Image.new_from_icon_name("view-pin-symbolic", Gtk.IconSize.MENU))
        self.pin_btn.set_active(bool(self.cfg.get("keep_above")))
        self._update_pin_tooltip()
        self.pin_btn.connect("toggled", self._toggle_pin)
        controls.pack_start(self.pin_btn, False, False, 0)
        header.pack_start(controls)
        self.set_titlebar(header)
        self.connect("window-state-event", self._window_state_changed)

    def _toggle_maximize(self, *_):
        if self.is_maximized():
            self.unmaximize()
        else:
            self.maximize()

    def _window_state_changed(self, _window, event):
        ctx = self.get_style_context()
        if event.new_window_state & Gdk.WindowState.MAXIMIZED:
            ctx.add_class("maximized")
        else:
            ctx.remove_class("maximized")
        return False

    def _update_pin_tooltip(self):
        text = "已置顶 · 点击取消" if self.pin_btn.get_active() else "窗口置顶"
        self.pin_btn.set_tooltip_text(text)
        self.pin_btn.get_accessible().set_name(text)

    def _toggle_pin(self, button):
        active = button.get_active()
        self.set_keep_above(active)
        self._update_pin_tooltip()
        # 仅切换窗口管理器状态，不重建窗口，避免丢失客户端装饰和窗口位置。
        cfg = load_config()
        cfg["keep_above"] = active
        path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=os.path.dirname(CONFIG_PATH),
                                             prefix=".config-", delete=False) as f:
                path = f.name
                json.dump(cfg, f, ensure_ascii=False, indent=2)
                f.write("\n")
            os.replace(path, CONFIG_PATH)
            self.cfg = cfg
        except OSError as e:
            button.set_tooltip_text(f"{'已置顶' if active else '未置顶'}（保存失败：{e}）")
        finally:
            if path and os.path.exists(path):
                os.unlink(path)

    def _card(self, parent):
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        frame.get_style_context().add_class("card")
        parent.pack_start(frame, False, False, 0)
        return frame

    def _style_account_menu(self, *_):
        # The popup has its own CSS tree, separate from the combobox button.
        popup = self.combo.get_popup_accessible()
        menu = popup.get_widget() if popup is not None else None
        if isinstance(menu, Gtk.Menu):
            menu.get_style_context().add_class("account-menu")

    def _tick(self):
        self.refresh()
        return True

    def _set_busy(self, busy, text=""):
        self.busy = busy
        for b in (self.refresh_btn, self.switch_btn, self.add_btn, self.rm_btn):
            b.set_sensitive(not busy)
        if text:
            self.status.set_text(text)

    def message(self, text, error=False):
        ctx = self.gpt_msg.get_style_context()
        ctx.remove_class("err")
        ctx.remove_class("ok-msg")
        ctx.add_class("err" if error else "ok-msg")
        self.gpt_msg.set_text(text)
        self.gpt_msg.set_visible(bool(text))

    def refresh(self, codex_only=False):
        if self.busy:
            return
        self._set_busy(True, "刷新中…")
        proxy = self.cfg.get("proxy") or None

        def work():
            try:
                g = codex_data(proxy)
            except Exception as e:
                g = {"account": {}, "accounts": [], "buckets": [], "updated": None, "source": None,
                     "error": f"读取失败：{e}"}
            a = None if codex_only else antigravity_data(proxy)
            GLib.idle_add(self.render, g, a)

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _clear(box):
        for c in box.get_children():
            box.remove(c)

    # ---------- 渲染 ----------
    def render(self, g, a):
        self.cfg = load_config()
        acc = g["account"]
        self.gpt_plan.set_text((acc.get("plan") or "未知").capitalize())
        sub = acc.get("email") or "未登录"
        if acc.get("until"):
            sub += f"　订阅至 {acc['until'][:10]}"
        self.gpt_sub.set_text(sub)
        self.accounts = g["accounts"]
        self.active_key = acc.get("key")
        self.combo.remove_all()
        for i, x in enumerate(self.accounts):
            mark = "● " if x["key"] == self.active_key else "　"
            self.combo.append(x["key"], mark + account_text(x))
        if self.active_key:
            self.combo.set_active_id(self.active_key)

        self._clear(self.gpt_box)
        for b in g["buckets"]:
            self.gpt_box.pack_start(bucket_row(b), False, False, 0)
        if g["source"] == "live":
            note = f"实时数据（app-server）：{fmt_local(g['updated'])}"
        elif g["source"] == "session":
            note = f"实时读取失败（{fmt_err(ca.LAST_ERROR)}），回退：最近一次 Codex 会话记录 {fmt_local(g['updated'])}（可能属于其他账号）"
        else:
            note = ""
        if note:
            self.gpt_box.pack_start(lbl(note, "sub"), False, False, 0)
        if g["error"]:
            self.gpt_box.pack_start(lbl(g["error"], "err"), False, False, 0)

        if a is not None:
            self.agy_plan.set_text(self.cfg.get("antigravity_plan") or "档位未提供")
            self._clear(self.agy_box)
            if a["credits"] is not None:
                self.agy_box.pack_start(lbl(f"G1 积分：{a['credits']}", "sub"), False, False, 0)
            for grp in a["groups"]:
                self.agy_box.pack_start(lbl(grp["name"], "group"), False, False, 0)
                for b in grp["buckets"]:
                    self.agy_box.pack_start(bucket_row(b), False, False, 0)
            if a["error"]:
                self.agy_box.pack_start(lbl(a["error"], "err"), False, False, 0)

        self.show_all()
        self.gpt_msg.set_visible(bool(self.gpt_msg.get_text()))
        if not self.is_maximized():
            self.resize(self.get_size()[0], 1)
        self._set_busy(False, "更新于 " + datetime.now().strftime("%H:%M:%S"))
        return False

    # ---------- 账号操作 ----------
    def on_switch(self, *_):
        key = self.combo.get_active_id()
        if not key or key == self.active_key:
            self.message("已是当前账号。")
            return
        target = next((x for x in self.accounts if x["key"] == key), {})
        restart = False
        if ca.app_main_pids():
            d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                                  buttons=Gtk.ButtonsType.NONE,
                                  text=f"切换到 {target.get('email') or key}？")
            d.format_secondary_text(
                "Codex 桌面应用正在运行，它在内存中仍持有旧账号凭据。\n"
                "推荐：关闭并重新启动 Codex 应用，使其立即使用新账号（进行中的任务会被中断）。\n"
                "终端中已打开的 codex 会话也需要重新启动。")
            d.add_button("取消", Gtk.ResponseType.CANCEL)
            d.add_button("仅切换凭据", 1)
            d.add_button("切换并重启 Codex", 2)
            d.set_default_response(2)
            resp = d.run()
            d.destroy()
            if resp not in (1, 2):
                return
            restart = resp == 2
        self._set_busy(True, "切换中…")
        self.message("正在切换账号…")

        def work():
            try:
                info = ca.switch(key, restart_app=restart)
                msg = f"已切换到 {info.get('email')}" + ("，Codex 应用已重启。" if restart else "。")
                if not restart and ca.app_main_pids():
                    msg += "Codex 应用需重启后才会使用新账号。"
                GLib.idle_add(self._after_action, msg, False)
            except Exception as e:
                GLib.idle_add(self._after_action, f"切换失败：{e}", True)

        threading.Thread(target=work, daemon=True).start()

    def _after_action(self, msg, error):
        self.message(msg, error)
        self._set_busy(False)
        self.refresh(codex_only=True)  # 切换后立即刷新额度
        return False

    def on_remove(self, *_):
        key = self.combo.get_active_id()
        if not key:
            return
        if key == self.active_key:
            self.message("不能移除当前正在使用的账号，请先切换到其他账号。", True)
            return
        target = next((x for x in self.accounts if x["key"] == key), {})
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.WARNING,
                              buttons=Gtk.ButtonsType.OK_CANCEL,
                              text=f"从面板移除 {target.get('email') or key}？")
        d.format_secondary_text("只删除本机保存的凭据副本，不会注销该 ChatGPT 账号。")
        resp = d.run()
        d.destroy()
        if resp == Gtk.ResponseType.OK:
            ca.remove_account(key)
            self.message("已移除。")
            self.refresh(codex_only=True)

    def on_add(self, *_):
        try:
            login = ca.Login(self.cfg.get("proxy") or None)
        except Exception as e:
            self.message(f"无法启动登录：{e}", True)
            return
        self._set_busy(True, "等待登录…")
        d = Gtk.MessageDialog(transient_for=self, modal=False, message_type=Gtk.MessageType.INFO,
                              buttons=Gtk.ButtonsType.CANCEL, text="添加 Codex 账号")
        d.format_secondary_markup("已在浏览器中打开 ChatGPT 登录页，请用要添加的账号登录。\n"
                                  "若浏览器未自动打开，请点击下方链接。\n"
                                  "（登录在独立目录进行，不影响当前账号）")
        link = Gtk.LinkButton(uri="https://chatgpt.com", label="等待登录链接…")
        link.set_sensitive(False)
        d.get_message_area().pack_start(link, False, False, 0)
        d.show_all()
        d.connect("response", lambda *_: login.cancel())

        def set_link(url):
            link.set_uri(url)
            link.set_label("打开登录页")
            link.set_sensitive(True)
            return False

        def work():
            for _ in login.lines():
                if login.url and not link.get_sensitive():
                    GLib.idle_add(set_link, login.url)
            info = login.finish()

            def done():
                d.destroy()
                if info:
                    self._after_action(f"已添加 {info.get('email')}，可在下拉框中选择并切换。", False)
                else:
                    self._after_action("未完成登录，未添加账号。", True)
                return False

            GLib.idle_add(done)

        threading.Thread(target=work, daemon=True).start()


def main():
    GLib.set_prgname(APP_ID)
    Gdk.set_program_class(APP_ID)
    GLib.set_application_name("AI 用量一览")
    Gtk.Window.set_default_icon_name(APP_ID)
    win = Panel()
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    win.gpt_msg.set_visible(False)
    Gtk.main()


if __name__ == "__main__":
    main()

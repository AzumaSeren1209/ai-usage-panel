#!/usr/bin/env python3
"""Windows frontend: a frameless, fully dark Tk canvas, independent of GTK3."""
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import webbrowser

import codex_accounts as ca
from usage_data import codex_data, antigravity_data, fmt_local, fmt_left

BG, CARD, FG, MUTED = '#1e1f24', '#2a2c33', '#eef2fa', '#929bad'
BLUE, GREEN, YELLOW, RED = '#91baff', '#70c99a', '#e5ba68', '#ef827b'
CONFIG = Path(os.environ.get('APPDATA', str(Path.home() / '.config'))) / 'AIUsagePanel' / 'config.json'
DEFAULT = {'keep_above': False, 'refresh_seconds': 120, 'antigravity_plan': '', 'proxy': ''}
ASSETS = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))


def load_config():
    try:
        return {**DEFAULT, **json.loads(CONFIG.read_text(encoding='utf-8'))}
    except (OSError, ValueError, TypeError):
        return dict(DEFAULT)


def save_config(cfg):
    ca._atomic_write(str(CONFIG), cfg)


class Panel:
    def __init__(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title('AI 用量一览 · Windows')
        self.root.configure(bg=BG)
        self.root.tk.call('tk', 'scaling', 1.0)
        available = set(tkfont.families(self.root))
        self.family = next((f for f in ('Microsoft YaHei UI', 'Microsoft YaHei', 'Noto Sans CJK SC',
                                       'Droid Sans Fallback', 'SimHei', 'Segoe UI') if f in available), 'Arial')
        self.cfg = load_config()
        self.width, self.height = 400, 730
        self.root.geometry('400x730+260+140')
        self.root.overrideredirect(True)
        self.root.attributes('-topmost', bool(self.cfg['keep_above']))
        self.canvas = tk.Canvas(self.root, bg=BG, highlightthickness=0, bd=0)
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<Configure>', self.resize)
        self.root.bind('<Map>', self.mapped)
        self.root.bind('<Escape>', lambda e: self.close_popup())
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.bind('<Alt-F4>', lambda e: self.close())
        self.root.bind('<Control-r>', lambda e: self.refresh())
        self.icons = {}
        for name in ('codex', 'antigravity'):
            try:
                image = tk.PhotoImage(file=str(ASSETS / 'icons' / (name + '.png')))
                self.icons[name] = image.subsample(max(1, image.width() // 20))
            except tk.TclError:
                pass
        self.codex = {'account': {}, 'accounts': [], 'buckets': [], 'error': '正在读取本机数据…'}
        self.agy = {'groups': [], 'credits': None, 'error': '正在读取本机数据…'}
        self.selected = None
        self.busy = False
        self.refresh_count = 0
        self.updated = '尚未刷新'
        self.popup = None
        self.login = None
        self.results = queue.Queue()
        self.maximized = False
        self.root.deiconify()
        self.root.after(80, self.native_frame)
        self.draw()
        self.root.after(120, self.refresh)
        self.root.after(100, self.poll)
        self.root.after(1000, self.auto_refresh)
        self.root.after(500, self.audit)

    def text(self, x, y, text, color=FG, size=12, bold=False, anchor='w', width=0):
        return self.canvas.create_text(x, y, text=text, fill=color, anchor=anchor,
                                       font=(self.family, -size, 'bold' if bold else 'normal'), width=width)

    def round(self, x, y, w, h, fill, radius=10, outline=''):
        r = min(radius, h / 2)
        points = [x+r,y,x+w-r,y,x+w,y,x+w,y+r,x+w,y+h-r,x+w,y+h,
                  x+w-r,y+h,x+r,y+h,x,y+h,x,y+h-r,x,y+r,x,y]
        return self.canvas.create_polygon(points, smooth=True, splinesteps=24,
                                          fill=fill, outline=outline)

    def button(self, x, y, w, label, command, disabled=False, accent=False):
        tag = f'button{len(self.canvas.find_all())}'
        shape = self.round(x, y, w, 32, '#354052' if accent else CARD, 7, '#454a56')
        txt = self.text(x+w/2, y+16, label, MUTED if disabled else FG, 13, anchor='center')
        for item in (shape, txt):
            self.canvas.addtag_withtag(tag, item)
        if not disabled:
            self.canvas.tag_bind(tag, '<Button-1>', lambda e: command())
            self.canvas.tag_bind(tag, '<Enter>', lambda e: self.canvas.itemconfigure(shape, fill='#414b60'))
            self.canvas.tag_bind(tag, '<Leave>', lambda e: self.canvas.itemconfigure(shape, fill='#354052' if accent else CARD))

    def resize(self, e):
        if (e.width, e.height) != (self.width, self.height):
            self.width, self.height = e.width, e.height
            self.draw()
            self.native_frame()

    def native_frame(self):
        """Keep a taskbar button and rounded corners without native white chrome."""
        if os.name != 'nt':
            return
        import ctypes
        from ctypes import wintypes
        user = ctypes.windll.user32
        user.GetParent.argtypes = [wintypes.HWND]
        user.GetParent.restype = wintypes.HWND
        user.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        user.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
        gdi = ctypes.windll.gdi32
        gdi.CreateRoundRectRgn.restype = wintypes.HRGN
        hwnd = user.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        style = user.GetWindowLongW(hwnd, -20)
        user.SetWindowLongW(hwnd, -20, (style | 0x40000) & ~0x80)
        region = gdi.CreateRoundRectRgn(0, 0, self.width+1, self.height+1, 22, 22)
        if not user.SetWindowRgn(hwnd, region, True):
            gdi.DeleteObject.argtypes = [wintypes.HRGN]
            gdi.DeleteObject(region)

    def draw(self):
        c, w = self.canvas, self.width
        c.delete('all')
        # Titlebar background is the exact same dark fill as the body.
        title = c.create_rectangle(0, 0, w, 56, fill=BG, outline=BG)
        label = self.text(w/2, 26, 'AI 用量一览', '#ffffff', 15, True, 'center')
        for item in (title, label):
            c.tag_bind(item, '<ButtonPress-1>', self.drag_start)
            c.tag_bind(item, '<B1-Motion>', self.drag)
            c.tag_bind(item, '<Double-Button-1>', lambda e: self.maximize())
        for x, color, action in ((20, '#ff5f57', self.close), (44, '#ffbd2e', self.minimize),
                                 (68, '#28c840', self.maximize)):
            i = c.create_oval(x, 20, x+15, 35, fill=color, outline='')
            c.tag_bind(i, '<Button-1>', lambda e, f=action: f())
        color = BLUE if self.cfg['keep_above'] else MUTED
        # Vector pushpin avoids depending on emoji glyph coverage under Wine.
        pin = 'pin'
        c.create_polygon(110,20,118,20,116,23,116,29,120,32,108,32,112,29,112,23,
                         fill=color, tags=pin)
        c.create_line(114,32,114,39,fill=color,tags=pin)
        c.tag_bind(pin, '<Button-1>', lambda e: self.toggle_pin())
        self.text(w-84, 78, self.updated, MUTED, 11, anchor='e')
        self.button(w-72, 62, 56, '刷新中' if self.busy else '刷新', self.refresh, self.busy)
        self.round(12, 104, w-24, 250, CARD, 12)
        self.brand('codex', 28, 126, 'Codex', self.codex.get('account', {}).get('plan') or '未登录')
        acc = self.codex.get('account') or {}
        email = acc.get('email') or '本机尚无登录账号'
        self.text(24, 152, self.shorten(email, 34), MUTED, 11)
        accounts = self.codex.get('accounts') or []
        chosen = next((a for a in accounts if a['key'] == self.selected), None)
        account_text = self.shorten((chosen or {}).get('email') or '选择 Codex 账号', 17)
        dropdown_width = w-202
        self.button(24, 168, dropdown_width, account_text + ' ▾', self.account_menu, not accounts or self.busy)
        for dx, label, action, accent in ((0, '切换', self.switch, True), (54, '添加', self.add, False),
                                          (108, '移除', self.remove, False)):
            self.button(w-172+dx, 168, 48, label, action, self.busy, accent)
        buckets = self.codex.get('buckets') or []
        self.bucket(215, buckets[0] if buckets else {'label': '5 小时额度'})
        self.bucket(273, buckets[1] if len(buckets)>1 else {'label': '每周额度'})
        if self.codex.get('error'):
            footer = self.codex['error']
        else:
            footer = ('实时数据 (app-server)' if self.codex.get('source') == 'live' else '会话记录（可能属于切换前账号）')
            footer += ' · ' + fmt_local(self.codex.get('updated'))
        self.text(24, 338, self.shorten(footer, 49), MUTED, 10)
        self.round(12, 364, w-24, max(350, self.height-376), CARD, 12)
        self.brand('antigravity', 28, 386, 'Antigravity', self.cfg.get('antigravity_plan') or '档位未提供')
        credits = self.agy.get('credits')
        self.text(24, 414, 'G1 积分：' + ('—' if credits is None else str(credits)), MUTED, 11)
        groups = self.agy.get('groups') or [{'name': 'Gemini Models', 'buckets': []},
                                          {'name': 'Claude and GPT models', 'buckets': []}]
        for i, group in enumerate(groups[:2]):
            y = 440 + i*140
            self.text(24, y, group.get('name') or '模型额度', BLUE, 12, True)
            bs = group.get('buckets') or []
            for j, name in enumerate(('5 小时额度', '每周额度')):
                self.bucket(y+25+j*58, bs[j] if j < len(bs) else {'label': name})
        if self.agy.get('error'):
            self.text(24, self.height-22, self.shorten(self.agy['error'], 48), MUTED, 10)

    @staticmethod
    def shorten(s, length):
        s = str(s).replace('\n', ' ')
        return s if len(s) <= length else s[:length-1]+'…'

    def brand(self, name, x, y, label, badge):
        if name in self.icons:
            self.canvas.create_image(x+5, y, image=self.icons[name])
        self.text(x+24, y, label, FG, 15, True)
        bx = x+24+(63 if name == 'codex' else 104)
        badge = self.shorten(str(badge).title(), 17)
        badge_width = tkfont.Font(family=self.family, size=-11, weight='bold').measure(badge)+14
        self.round(bx, y-11, badge_width, 22, BLUE, 7)
        self.text(bx+7, y, badge, '#172740', 11, True)

    def bucket(self, y, b):
        w = self.width
        self.text(24, y, b.get('label') or '额度', BLUE, 12)
        r = b.get('remaining')
        self.text(w-24, y, '暂无数据' if r is None else f'剩余 {r:.0%}', FG, 12, True, 'e')
        self.round(24, y+12, w-48, 9, '#393c44', 4, '#a3a8b2')
        if r is not None:
            r = min(1, max(0, float(r)))
            if r:
                self.round(24, y+12, (w-48)*r, 9, GREEN if r>=.4 else YELLOW if r>=.15 else RED, 4)
        reset = b.get('reset')
        desc = '等待本机 CLI / 会话数据' if r is None else f'重置：{fmt_local(reset)}   {fmt_left(reset)}'
        self.text(24, y+35, desc, MUTED, 10)

    def drag_start(self, e):
        self.drag_offset = (e.x_root-self.root.winfo_x(), e.y_root-self.root.winfo_y())

    def drag(self, e):
        if not self.maximized and hasattr(self, 'drag_offset'):
            x, y = self.drag_offset
            self.root.geometry(f'+{e.x_root-x}+{e.y_root-y}')

    def toggle_pin(self):
        value = not self.cfg['keep_above']
        try:
            save_config({**self.cfg, 'keep_above': value})
        except OSError:
            self.dialog('配置未保存', '无法写入用户配置目录，请检查目录权限。')
            return
        self.cfg['keep_above'] = value
        self.root.attributes('-topmost', value)
        self.draw()

    def minimize(self):
        self.close_popup()
        if os.name == 'nt':
            # Toggling overrideredirect around Tk.iconify briefly creates a native
            # light frame under Wine. Minimize the existing HWND instead.
            import ctypes
            from ctypes import wintypes
            user = ctypes.windll.user32
            user.GetParent.argtypes = [wintypes.HWND]
            user.GetParent.restype = wintypes.HWND
            user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            hwnd = user.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            user.ShowWindow(hwnd, 6)
            return
        self.root.overrideredirect(False)
        self.root.iconify()

    def mapped(self, e):
        if os.name == 'nt':
            return  # Native ShowWindow restores the existing frameless HWND.
        if e.widget == self.root and self.root.state() == 'normal':
            self.root.after(50, lambda: self.root.overrideredirect(True))

    def maximize(self):
        if self.maximized:
            self.root.geometry(self.restore_geometry)
        else:
            self.restore_geometry = self.root.geometry()
            self.root.geometry(f'{self.root.winfo_screenwidth()}x{self.root.winfo_screenheight()}+0+0')
        self.maximized = not self.maximized

    def close_popup(self):
        if self.popup:
            self.popup.grab_release()
            self.popup.destroy()
            self.popup = None

    def dialog_button(self, parent, label, action):
        # Use the same direct pointer handling as the canvas controls. This
        # avoids native Tk Button activation/press tracking differences in Wine.
        b = tk.Label(parent, text=label, bg='#354052', fg=FG,
                     font=(self.family,-12), padx=16, pady=7, cursor='hand2')
        b.bind('<Button-1>', lambda e: action())
        b.bind('<Enter>', lambda e: b.configure(bg='#414b60'))
        b.bind('<Leave>', lambda e: b.configure(bg='#354052'))
        return b

    def popup_window(self, width, height):
        self.close_popup()
        p = self.popup = tk.Toplevel(self.root)
        p.title('AI 用量一览 · 对话框')
        p.transient(self.root)
        p.overrideredirect(True)
        p.configure(bg=CARD, highlightbackground='#4b5260', highlightthickness=1)
        p.attributes('-topmost', True)
        p.geometry(f'{width}x{height}+{self.root.winfo_x()+20}+{self.root.winfo_y()+175}')
        p.bind('<Escape>', lambda e: self.close_popup())
        def show():
            if p.winfo_exists():
                p.lift(self.root)
                p.focus_force()
                p.grab_set()
        p.after(80, show)
        return p

    def dialog(self, title, body, confirm=None):
        p = self.popup_window(360, 185)
        tk.Label(p, text=title, bg=CARD, fg=FG, font=(self.family,-15,'bold')).pack(pady=(14,6))
        tk.Label(p, text=body, bg=CARD, fg=MUTED, font=(self.family,-12), wraplength=325).pack(pady=6)
        f = tk.Frame(p,bg=CARD); f.pack(side='bottom',pady=12)
        def finish():
            self.close_popup()
            if confirm:
                confirm()
        for text, action in [('确定', finish), ('关闭', self.close_popup)]:
            self.dialog_button(f, text, action).pack(side='left',padx=6)

    def account_menu(self):
        accounts = self.codex.get('accounts') or []
        p = self.popup_window(350, min(300, len(accounts)*36+10))
        # Canvas menu keeps the popup dark on Wine and native Windows alike.
        c = tk.Canvas(p,bg=CARD,highlightthickness=0,scrollregion=(0,0,350,len(accounts)*36+10))
        c.pack(fill='both',expand=True)
        c.bind('<MouseWheel>',lambda e: c.yview_scroll(-1 if e.delta>0 else 1,'units'))
        for i, a in enumerate(accounts):
            label = ('● ' if a['key'] == self.codex.get('account',{}).get('key') else '   ')
            label += self.shorten(a.get('email') or '未知账号', 28)+' · '+str(a.get('plan') or '—')
            tag = 'account'+str(i)
            c.create_rectangle(0,5+i*36,350,40+i*36,fill=CARD,outline='',tags=tag)
            c.create_text(10,22+i*36,text=label,anchor='w',fill=FG,font=(self.family,-12),tags=tag)
            def choose(e, key=a['key']):
                self.selected=key; self.close_popup(); self.draw()
            c.tag_bind(tag,'<Button-1>',choose)
        # Wine can emit a transient FocusOut while mapping a topmost popup.
        # Keep the menu open until selection, Escape, or another panel action.
        p.focus_force()

    def run_worker(self, fn, handler):
        def work():
            try:
                value = fn(); self.results.put((handler, value, None))
            except Exception as e:
                logging.exception('Background operation failed')
                self.results.put((handler, None, e))
        threading.Thread(target=work,daemon=True).start()

    def refresh(self):
        if self.busy:
            return
        self.busy=True; self.draw()
        def collect():
            return codex_data(self.cfg.get('proxy')), antigravity_data(self.cfg.get('proxy'))
        def done(value, error):
            self.busy=False
            if error:
                self.codex['error']='读取失败，请检查本机 CLI 与日志'
            else:
                self.codex, self.agy = value
                keys = [a['key'] for a in self.codex.get('accounts',[])]
                if self.selected not in keys:
                    self.selected=self.codex.get('account',{}).get('key') or next(iter(keys),None)
                self.updated='更新于 '+time.strftime('%H:%M:%S')
                self.refresh_count+=1
            self.last_refresh=time.monotonic(); self.draw()
        self.run_worker(collect,done)

    def auto_refresh(self):
        try:
            seconds=max(15,float(self.cfg.get('refresh_seconds',120)))
        except (TypeError,ValueError):
            seconds=120
        if not self.busy and time.monotonic()-getattr(self,'last_refresh',time.monotonic())>=seconds:
            self.refresh()
        self.root.after(1000,self.auto_refresh)

    def switch(self):
        if not self.selected:
            self.dialog('切换账号', '请先添加并选择一个 Codex 账号。'); return
        def apply():
            self.busy=True; self.draw()
            def done(value,error):
                self.busy=False
                self.dialog('切换失败' if error else '已切换账号',
                            str(error) if error else '请重启正在运行的 Codex，使新账号生效。')
                self.refresh()
            self.run_worker(lambda: ca.switch(self.selected, restart_app=False),done)
        self.dialog('切换 Codex 账号', '将更新本机 Codex 登录。正在运行的 Codex 需要手动重启。', apply)

    def remove(self):
        if not self.selected:
            self.dialog('移除账号', '请先选择已保存的账号。'); return
        def apply():
            try:
                # Current auth stays intact; sync_current will re-add active account on refresh.
                ca.remove_account(self.selected)
                self.codex['accounts']=ca.list_accounts(); self.selected=None; self.draw()
            except OSError:
                self.dialog('移除失败', '无法删除账号副本，请检查目录权限。')
        self.dialog('移除账号', '仅删除保存的账号副本；当前登录保持有效，刷新时会重新保存当前账号。', apply)

    def add(self):
        if self.login:
            return
        try:
            self.login=ca.Login(self.cfg.get('proxy'))
        except Exception as e:
            self.dialog('无法添加账号', str(e)); return
        self.busy=True; self.draw()
        login=self.login
        p=self.popup_window(360,220)
        tk.Label(p,text='添加 Codex 账号',bg=CARD,fg=FG,font=(self.family,-15,'bold')).pack(pady=14)
        status=tk.Label(p,text='正在启动官方登录…',bg=CARD,fg=MUTED,wraplength=330,font=(self.family,-12))
        status.pack(pady=12)
        def cancel():
            login.cancel(); self.close_popup()
        self.dialog_button(p, '取消登录', cancel).pack(side='bottom',pady=12)
        p.bind('<Escape>', lambda e: cancel())
        self.login_status=status
        def work():
            for line in login.lines():
                if login.url:
                    self.results.put((self.open_login_url,login.url,None)); break
            for _ in login.lines():
                pass
            return login.finish()
        def done(value,error):
            self.login=None; self.busy=False; self.close_popup()
            self.dialog('登录完成' if value else '登录未完成',
                        '账号已保存，请选择后点击切换。' if value else '登录已取消或失败，可稍后重试。')
            self.refresh()
        self.run_worker(work,done)

    def open_login_url(self,url,error):
        if self.login:
            webbrowser.open(url)
            if self.popup and self.login_status.winfo_exists():
                self.login_status.configure(text='请在浏览器完成登录。\n登录后账号会自动保存。')

    def poll(self):
        try:
            while True:
                handler,value,error=self.results.get_nowait(); handler(value,error)
        except queue.Empty:
            pass
        self.root.after(100,self.poll)

    def audit(self):
        # Opt-in UI-only diagnostics used by real Wine mouse tests. No account information.
        dest=os.environ.get('AI_USAGE_PANEL_TEST_REPORT')
        if dest:
            data={'font':self.family,'geometry':self.root.geometry(),'topmost':bool(self.root.attributes('-topmost')),
                  'keep_above':self.cfg['keep_above'],'refresh_count':self.refresh_count,'busy':self.busy,
                  'codex_buckets':len(self.codex.get('buckets',[])), 'agy_groups':len(self.agy.get('groups',[])),
                  'popup_open':bool(self.popup), 'account_count':len(self.codex.get('accounts',[]))}
            Path(dest).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
        self.root.after(500,self.audit)

    def close(self):
        if getattr(self, 'closing', False):
            return
        self.closing = True
        if self.login:
            self.login.cancel()
        self.close_popup()
        # Leave the pointer callback before destroying the canvas and its Tcl
        # commands. Wine/Tk can otherwise receive the pending release on freed UI.
        self.root.withdraw()
        self.root.after(250, self.finish_close)

    def finish_close(self):
        self.root.quit()
        self.root.destroy()


def main():
    log_dir=Path(os.environ.get('LOCALAPPDATA',str(Path.home()/'.local/state'))) / 'AIUsagePanel'
    log_dir.mkdir(parents=True,exist_ok=True)
    handler=RotatingFileHandler(log_dir/'application.log',maxBytes=500_000,backupCount=2,encoding='utf-8')
    logging.basicConfig(level=logging.INFO,handlers=[handler],format='%(asctime)s %(levelname)s %(message)s')
    app=Panel()
    def report(exc,value,tb):
        logging.error('UI callback failed',exc_info=(exc,value,tb))
        app.dialog('操作未完成','请查看 application.log 获取详细信息。')
    app.root.report_callback_exception=report
    app.root.mainloop()


if __name__ == '__main__':
    main()

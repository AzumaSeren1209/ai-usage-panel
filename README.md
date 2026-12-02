# AI 用量一览

Ubuntu GTK3 桌面应用，查看 Codex 与 Antigravity 用量，管理本机 Codex 账号。

```bash
./build_and_install.sh --run       # 检查、生成 deb、免 sudo 安装并重启
python3 watch_and_run.py           # 启动时打包运行，修改后自动重新打包运行
python3 watch_and_run.py --no-initial  # 仅监听后续修改
```

监听源码、打包脚本、VERSION 和整个 icons/，内容变化后防抖 0.5 秒。不监听配置、dist 或缓存，避免安装触发循环。构建串行执行，失败会继续监听；语法检查在安装和关闭旧窗口之前执行。Ctrl+C 退出监听，已启动的面板继续运行。

## 安装位置

- Debian 包：`dist/ai-usage-panel_1.0.0_all.deb`（版本取自 `VERSION`）
- 用户应用：`~/.local/opt/ai-usage-panel/`
- 启动命令：`~/.local/bin/ai-usage-panel`
- 应用菜单：`~/.local/share/applications/ai-usage-panel.desktop`，搜索“AI 用量一览”或 Codex
- 桌面快捷方式：`~/桌面/AI用量一览.desktop`
- 图标：`~/.local/share/icons/hicolor/256x256/apps/ai-usage-panel.png`
- 配置：`${XDG_CONFIG_HOME:-~/.config}/ai-usage-panel/config.json`
- 日志：`${XDG_STATE_HOME:-~/.local/state}/ai-usage-panel/application.log`

首次安装优先迁移旧用户安装目录的 config.json，其次迁移源码目录的 config.json。固定配置已存在时不覆盖，旧配置文件保留。后续请编辑固定配置。源码直接运行也使用同一配置位置。个人配置和账号凭据不进入 deb；账号仍由原有 `~/.codex` 管理。

打包需要系统 Python3、python3-gi、GTK3/GdkPixbuf introspection、dpkg-deb 和 desktop-file-utils；图标缓存工具存在时自动刷新。使用 `/usr/bin/python3`，不依赖 Conda。Codex 和 Antigravity 数据读取仍需原有官方客户端/CLI。

需要系统范围安装时：`sudo apt install ./dist/ai-usage-panel_1.0.0_all.deb`。用户安装无须此步骤。系统安装放在 `/usr/lib/ai-usage-panel`，提供 `/usr/bin/ai-usage-panel` 和系统桌面入口。两种安装共用配置；同时存在时应用菜单优先使用用户入口。

## 验证

```bash
/usr/bin/python3 -m unittest -v test_packaging.py
python3 -m py_compile usage_panel.py codex_accounts.py build_install.py watch_and_run.py
dpkg-deb -c dist/ai-usage-panel_1.0.0_all.deb
desktop-file-validate ~/.local/share/applications/ai-usage-panel.desktop
```

测试在临时目录模拟构建，覆盖内容修改、图标增删、忽略输出目录、防抖、初始构建与跳过初始构建、构建失败后继续监听及恢复。

## Windows 便携版

Windows 使用独立的 `usage_panel_win.py`（Tk 自绘深色界面），Linux GTK3 入口与原安装/监听脚本保持原样。数据读取模块为 `usage_data.py`，账号模块共用跨平台的 `codex_accounts.py`。

```bash
./build_windows.sh  # 使用已有 Wine，在专用 ~/.cache/ai-usage-panel-wine 中打包
```

真实 Windows 下运行 `build_windows.bat`。产物为 `dist/windows/AIUsagePanel.exe` 与 `dist/ai-usage-panel-windows.zip`。操作、CLI、配置位置和 Wine 隔离说明见 [WINDOWS.md](WINDOWS.md)。

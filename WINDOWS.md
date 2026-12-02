AI 用量一览 — Windows 便携版

运行 AIUsagePanel.exe，无须安装 Python。支持 Windows 10/11 x64。
解压 ZIP 后双击即可；便携表示无安装步骤，用户配置仍保存在用户目录。

红色按钮关闭，黄色最小化，绿色切换最大化，图钉切换置顶。
拖动标题栏移动窗口；每 120 秒自动刷新，也可手动刷新。

配置：%APPDATA%\AIUsagePanel\config.json
日志：%LOCALAPPDATA%\AIUsagePanel\application.log
账号：%USERPROFILE%\.codex（尊重 CODEX_HOME 环境变量）。
需要 Windows 本机 Codex CLI（codex.exe / codex.cmd）和 agy CLI 在 PATH 中。
未安装 CLI 时显示清楚状态；Codex 可回退到本机会话日志，可能属于切换前的账号。
Windows 不自动关闭 Codex 桌面应用，切换账号后请自行重启 Codex。
添加账号使用隔离临时 CODEX_HOME 启动官方 codex login；关闭登录窗口会取消登录。
移除仅删除账号库副本，不会退出当前登录。
凭据不会打入 EXE 或 ZIP。请妥善保管 .codex 目录。

源码打包：
真实 Windows：安装 Python 3.11 x64（包含 Tcl/Tk 和 pip），运行 build_windows.bat。
Linux：./build_windows.sh
Linux 脚本仅调用本机已有 Wine，固定使用 ~/.cache/ai-usage-panel-wine，
不安装 Wine，不访问 ~/.wine 或游戏 prefix。可通过 WINE_BIN 指定已有 Wine。
Python 安装器下载和 pip 默认使用 http://127.0.0.1:7890，可设置 BUILD_PROXY。
Wine 中文字体仅链接系统 Noto CJK 字体到独立 prefix，字体不随便携包分发。
输出：dist/windows/AIUsagePanel.exe、dist/ai-usage-panel-windows.zip。

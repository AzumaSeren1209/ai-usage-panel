@echo off
setlocal
cd /d "%~dp0"
py -3.11 -m venv build\windows-venv
if errorlevel 1 exit /b 1
build\windows-venv\Scripts\python -m pip install pyinstaller==6.11.1
if errorlevel 1 exit /b 1
build\windows-venv\Scripts\python -m PyInstaller --noconfirm --clean --onefile --windowed --name AIUsagePanel --icon "%CD%\icons\windows.ico" --add-data "%CD%\icons;icons" --distpath dist\windows --workpath build\windows --specpath build usage_panel_win.py
if errorlevel 1 exit /b 1
powershell -NoProfile -Command "$d='build\windows-portable\AIUsagePanel'; New-Item -Force -ItemType Directory $d | Out-Null; Copy-Item dist\windows\AIUsagePanel.exe $d; Copy-Item WINDOWS.md ($d+'\README.txt'); Compress-Archive -Force -Path build\windows-portable\AIUsagePanel -DestinationPath dist\ai-usage-panel-windows.zip"
exit /b %errorlevel%

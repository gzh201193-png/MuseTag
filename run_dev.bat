@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0"
where pyw >nul 2>nul
if %errorlevel%==0 (
    start "" pyw "%~dp0main.py"
    exit /b 0
)
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "%~dp0main.py"
    exit /b 0
)
where python >nul 2>nul
if %errorlevel%==0 (
    python "%~dp0main.py"
    exit /b 0
)
echo 未找到 Python 3.10+，请先安装 Python 或使用打包版 MuseTag.exe。
pause

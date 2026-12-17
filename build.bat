@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Wire Colorizer - Build portable exe

rem ============================================================
rem  One-click build script (zero pre-install).
rem  Always uses a bundled Python 3.12.8 in the .python folder
rem  (downloaded automatically), so the result does not depend
rem  on whatever Python version is installed on this PC.
rem  Output: dist folder with the portable exe app.
rem  First build needs internet; afterwards it works offline.
rem ============================================================

set "VPY=.python\python.exe"

rem ---- 1. Prepare bundled Python 3.12.8 ----
if not exist "%VPY%" (
    echo [1/4] Downloading Python 3.12.8, please wait...
    call :download_python
    if errorlevel 1 goto :fail
) else (
    echo [1/4] Bundled Python ready.
)

rem ---- 2. Install dependencies (pinned versions, binary wheels only) ----
"%VPY%" -c "import PySide6, numpy, scipy, skimage, PIL, PyInstaller" 2>nul
if errorlevel 1 (
    echo [2/4] Installing dependencies, first run needs internet, a few minutes...
    "%VPY%" -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
    "%VPY%" -m pip install --only-binary=:all: -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt "pyinstaller==6.14.2"
    if errorlevel 1 "%VPY%" -m pip install --only-binary=:all: -r requirements.txt "pyinstaller==6.14.2"
    if errorlevel 1 goto :fail
) else (
    echo [2/4] Dependencies ready.
)

rem ---- 3. PyInstaller build (onedir portable) ----
echo [3/4] Building exe, please wait 1-3 minutes...
"%VPY%" -m PyInstaller --noconfirm --clean --windowed ^
    --name "WireColorizer" ^
    --icon app.ico ^
    --add-data "app.ico;." ^
    --collect-all skimage ^
    --exclude-module PySide6.QtWebEngineCore ^
    --exclude-module PySide6.QtWebEngineWidgets ^
    --exclude-module PySide6.QtQml ^
    --exclude-module PySide6.QtQuick ^
    --exclude-module PySide6.Qt3DCore ^
    --exclude-module PySide6.QtMultimedia ^
    main.py
if errorlevel 1 goto :fail

rem ---- 4. Done ----
echo.
echo [4/4] Build finished!
echo Portable app: dist\WireColorizer\WireColorizer.exe
echo Copy the whole dist\WireColorizer folder anywhere and run the exe.
echo.
pause
exit /b 0

:download_python
set "PYVER=3.12.8"
set "PYINSTALLER=python-%PYVER%-amd64.exe"
curl.exe -L --fail -o "%PYINSTALLER%" "https://www.python.org/ftp/python/%PYVER%/%PYINSTALLER%"
if not exist "%PYINSTALLER%" (
    powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/%PYVER%/%PYINSTALLER%' -OutFile '%PYINSTALLER%'"
)
if not exist "%PYINSTALLER%" (
    echo Download failed. Check your network and retry.
    exit /b 1
)
echo Installing Python into .python folder (silent, no system changes)...
"%PYINSTALLER%" /quiet InstallAllUsers=0 PrependPath=0 Include_launcher=0 Include_test=0 TargetDir="%CD%\.python"
del "%PYINSTALLER%"
if not exist ".python\python.exe" (
    echo Python install failed. Please retry, or check antivirus software.
    exit /b 1
)
exit /b 0

:fail
echo.
echo Build failed. See the messages above. Common causes: network, antivirus.
echo See README.md for manual steps.
pause
exit /b 1

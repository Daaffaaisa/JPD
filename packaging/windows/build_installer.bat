@echo off
setlocal
title Build Just Press Download Windows Installer (Inno Setup 6)
cd /d "%~dp0..\.."

set "APP_VERSION=1.0.0"
if not "%~1"=="" set "APP_VERSION=%~1"

set "PY_CMD=uv run python"
if exist ".venv\Scripts\python.exe" set "PY_CMD=.venv\Scripts\python.exe"

echo =================================================================
echo Building Just Press Download Installer v%APP_VERSION%
echo =================================================================

if not exist "dist\JustPressDownload\JustPressDownload.exe" (
    echo [1/4] Building PyInstaller executables...
    call build_exe.bat --nopause || exit /b 1
) else (
    echo [1/4] Using existing dist\JustPressDownload binaries...
)

echo [2/4] Building multi-browser extension packages...
"%PY_CMD%" scripts\build_extensions.py --out-dir "dist" || exit /b 1

echo [2.5/4] Ensuring official LGPL FFmpeg binary for HD video muxing...
"%PY_CMD%" scripts\fetch_ffmpeg.py --out-dir "build_cache\ffmpeg" || exit /b 1

echo [3/4] Staging installer files into dist\installer_stage...
set "STAGE=dist\installer_stage"
if exist "%STAGE%" rmdir /S /Q "%STAGE%"
mkdir "%STAGE%" || exit /b 1
mkdir "%STAGE%\bin" || exit /b 1
mkdir "%STAGE%\docs" || exit /b 1
mkdir "%STAGE%\extensions" || exit /b 1

robocopy "dist\JustPressDownload" "%STAGE%" /E /NFL /NDL /NJH /NJS /nc /ns /np >nul
if errorlevel 8 exit /b 1
copy /Y "dist\JustPressDownloadHost\JustPressDownloadHost.exe" "%STAGE%\JustPressDownloadHost.exe" >nul || exit /b 1
robocopy "dist\JustPressDownloadHost\_internal" "%STAGE%\_internal" /E /NFL /NDL /NJH /NJS /nc /ns /np >nul
if errorlevel 8 exit /b 1
copy /Y "build_cache\ffmpeg\ffmpeg.exe" "%STAGE%\bin\ffmpeg.exe" >nul || exit /b 1
if exist "build_cache\ffmpeg\FFMPEG_LICENSE.txt" copy /Y "build_cache\ffmpeg\FFMPEG_LICENSE.txt" "%STAGE%\docs\FFMPEG_LICENSE.txt" >nul
robocopy "dist\extension-chromium" "%STAGE%\extensions\extension-chromium" /E /NFL /NDL /NJH /NJS /nc /ns /np >nul
if errorlevel 8 exit /b 1
robocopy "dist\extension-firefox" "%STAGE%\extensions\extension-firefox" /E /NFL /NDL /NJH /NJS /nc /ns /np >nul
if errorlevel 8 exit /b 1
copy /Y "dist\extension-firefox.zip" "%STAGE%\extensions\extension-firefox.zip" >nul || exit /b 1
copy /Y "docs\EXTENSION_INSTALL.md" "%STAGE%\docs\EXTENSION_INSTALL.md" >nul || exit /b 1
copy /Y "LICENSE" "%STAGE%\LICENSE" >nul || exit /b 1
copy /Y "THIRD_PARTY_NOTICES.txt" "%STAGE%\THIRD_PARTY_NOTICES.txt" >nul || exit /b 1
copy /Y "README.md" "%STAGE%\README.md" >nul || exit /b 1

echo [4/4] Compiling Inno Setup installer...
set "ISCC_EXE="
for %%P in (
    "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
    "%ProgramFiles%\Inno Setup 6\ISCC.exe"
    "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
) do (
    if exist %%P set "ISCC_EXE=%%~P"
)
if "%ISCC_EXE%"=="" (
    for /f "delims=" %%I in ('where iscc 2^>nul') do set "ISCC_EXE=%%I"
)
if "%ISCC_EXE%"=="" (
    echo [ERROR] Inno Setup 6 ^(ISCC.exe^) not found.
    echo Install it locally with: winget install JRSoftware.InnoSetup
    exit /b 1
)

"%ISCC_EXE%" /DAppVersion="%APP_VERSION%" /DStageDir="%CD%\%STAGE%" /DOutputDirPath="%CD%\dist" "packaging\windows\installer.iss" || exit /b 1

echo.
echo =================================================================
echo SUCCESS: dist\JustPressDownload-Setup-%APP_VERSION%.exe created!
echo =================================================================
exit /b 0

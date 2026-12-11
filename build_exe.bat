@echo off
title Build JustPressDownload (JPD) Standalone EXE
cd /d "%~dp0"
echo =================================================================
echo Building JustPressDownload (JPD) Standalone Windows Executable (.exe)
echo =================================================================
echo.

taskkill /F /IM "JustPressDownload.exe" >nul 2>&1
taskkill /F /IM "Just Press Download.exe" >nul 2>&1
taskkill /F /IM "JustPressDownloadHost.exe" >nul 2>&1
if exist "dist\*.exe" del /Q "dist\*.exe" >nul 2>&1

set "PY_CMD=python"
if exist ".venv\Scripts\python.exe" (
    set "PY_CMD=.venv\Scripts\python.exe"
) else (
    where python >nul 2>&1 || set "PY_CMD=uv run python"
)

"%PY_CMD%" -m PyInstaller -y --noupx --noconsole --onedir --manifest "packaging\windows\app.manifest" --version-file "packaging\windows\version_info.txt" --name "JustPressDownload" --icon "icon.ico" --add-data "icon.ico;." --add-data "icon.png;." --add-data "manifests\extension_allowlist.json;manifests" --paths "src" --hidden-import "PIL" --hidden-import "PIL.ImageTk" --hidden-import "requests" --hidden-import "yt_dlp" --hidden-import "pystray" --hidden-import "pystray._win32" --hidden-import "jpd_core.browser_ident" --hidden-import "jpd_core.extension_allowlist" --hidden-import "jpd_core.rules" --hidden-import "jpd_core.clipboard" --hidden-import "jpd_core.browser_registry" --hidden-import "jpd_core.updater" --hidden-import "jpd_core.ffmpeg_manager" --hidden-import "jpd_core.release_notes" --hidden-import "jpd_gui.dialog_extension_guide" --hidden-import "jpd_gui.ext_guide_illustrations" --hidden-import "jpd_gui.dialog_feedback" --hidden-import "jpd_gui.dialog_whats_new" main_app.py || goto :build_failed

"%PY_CMD%" -m PyInstaller -y --noupx --noconsole --onedir --manifest "packaging\windows\app.manifest" --version-file "packaging\windows\version_info_host.txt" --name "JustPressDownloadHost" --icon "icon.ico" --add-data "manifests\extension_allowlist.json;manifests" --paths "src" --hidden-import "jpd_core.browser_ident" --hidden-import "jpd_core.extension_allowlist" --hidden-import "jpd_core.installer_setup" --hidden-import "jpd_core.ffmpeg_manager" --hidden-import "jpd_core.rules" --hidden-import "jpd_core.security" --hidden-import "jpd_gui.settings" --exclude-module "tkinter" --exclude-module "_tkinter" --exclude-module "PIL" --exclude-module "pystray" --exclude-module "yt_dlp" --exclude-module "requests" --exclude-module "urllib3" --exclude-module "Cryptodome" --exclude-module "secretstorage" --exclude-module "curl_cffi" --exclude-module "mutagen" host_app.py || goto :build_failed

robocopy "dist\JustPressDownload\_internal" "_internal" /MIR /NFL /NDL /NJH /NJS /nc /ns /np >nul
if errorlevel 8 goto :build_failed
robocopy "dist\JustPressDownloadHost\_internal" "_internal" /E /NFL /NDL /NJH /NJS /nc /ns /np >nul
if errorlevel 8 goto :build_failed

if exist "Just Press Download.exe" del /Q "Just Press Download.exe" >nul 2>&1
if exist "dist\JustPressDownload\Just Press Download.exe" del /Q "dist\JustPressDownload\Just Press Download.exe" >nul 2>&1
copy /Y "dist\JustPressDownload\JustPressDownload.exe" "JustPressDownload.exe" >nul
if errorlevel 1 goto :build_failed
copy /Y "dist\JustPressDownloadHost\JustPressDownloadHost.exe" "JustPressDownloadHost.exe" >nul
if errorlevel 1 goto :build_failed
copy /Y "icon.ico" "dist\JustPressDownload\icon.ico" >nul
copy /Y "icon.png" "dist\JustPressDownload\icon.png" >nul
copy /Y "icon.ico" "dist\JustPressDownload\_internal\icon.ico" >nul
copy /Y "icon.png" "dist\JustPressDownload\_internal\icon.png" >nul
copy /Y "icon.ico" "_internal\icon.ico" >nul
copy /Y "icon.png" "_internal\icon.png" >nul
if exist "JustPressDownload.spec" del /Q "JustPressDownload.spec" >nul 2>&1
if exist "JustPressDownloadHost.spec" del /Q "JustPressDownloadHost.spec" >nul 2>&1

echo.
echo =================================================================
echo SUCCESS: JustPressDownload.exe and JustPressDownloadHost.exe created ^(ONEDIR INSTANT LAUNCH, HIGH-DPI AWARE^)
echo =================================================================
goto :done

:build_failed
echo.
echo [ERROR] Build failed.
exit /b 1

:done
if /I not "%~1"=="--nopause" pause

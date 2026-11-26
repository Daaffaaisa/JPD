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

uv run python -m PyInstaller -y --noupx --noconsole --onedir --manifest "app.manifest" --version-file "version_info.txt" --name "JustPressDownload" --icon "icon.ico" --add-data "icon.ico;." --add-data "icon.png;." --paths "src" --hidden-import "PIL" --hidden-import "PIL.ImageTk" --hidden-import "requests" --hidden-import "yt_dlp" --hidden-import "pystray" --hidden-import "pystray._win32" main_app.py
if errorlevel 1 goto :build_failed

uv run python -m PyInstaller -y --noupx --onedir --manifest "app.manifest" --version-file "version_info_host.txt" --name "JustPressDownloadHost" --icon "icon.ico" host_app.py
if errorlevel 1 goto :build_failed

robocopy "dist\JustPressDownload\_internal" "_internal" /MIR /NFL /NDL /NJH /NJS /nc /ns /np >nul
if errorlevel 8 goto :build_failed

copy /Y "dist\JustPressDownload\JustPressDownload.exe" "Just Press Download.exe" >nul
if errorlevel 1 goto :build_failed
copy /Y "dist\JustPressDownload\JustPressDownload.exe" "JustPressDownload.exe" >nul
if errorlevel 1 goto :build_failed
copy /Y "dist\JustPressDownload\JustPressDownload.exe" "dist\JustPressDownload\Just Press Download.exe" >nul
if errorlevel 1 goto :build_failed
copy /Y "dist\JustPressDownloadHost\JustPressDownloadHost.exe" "JustPressDownloadHost.exe" >nul
if errorlevel 1 goto :build_failed
copy /Y "icon.ico" "dist\JustPressDownload\icon.ico" >nul
copy /Y "icon.png" "dist\JustPressDownload\icon.png" >nul
copy /Y "icon.ico" "dist\JustPressDownload\_internal\icon.ico" >nul
copy /Y "icon.png" "dist\JustPressDownload\_internal\icon.png" >nul
copy /Y "icon.ico" "_internal\icon.ico" >nul
copy /Y "icon.png" "_internal\icon.png" >nul

echo.
echo =================================================================
echo SUCCESS: "Just Press Download.exe" and JustPressDownloadHost.exe created ^(ONEDIR INSTANT LAUNCH, HIGH-DPI AWARE^)
echo =================================================================
goto :done

:build_failed
echo.
echo [ERROR] Build failed.
exit /b 1

:done
if /I not "%~1"=="--nopause" pause

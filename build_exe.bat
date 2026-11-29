@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "VENV=%~dp0.venv_build"

echo ============================================================
echo   DesktopPanel -- Derleme Araci
echo ============================================================
echo.

:: ---- 1. Sanal ortam (yoksa olustur, varsa atla) ----
if not exist "%VENV%\Scripts\python.exe" (
  echo [1/4] Temiz sanal ortam olusturuluyor...
  python -m venv "%VENV%"
  if errorlevel 1 goto hata
) else (
  echo [1/4] Sanal ortam zaten mevcut, atlaniyor.
)

:: ---- 2. Paketler ----
:: pyside6-essentials degil tam pyside6 lazim (QtMultimedia icin)
echo.
echo [2/4] Paketler kuruluyor...
echo       pip, pyinstaller, pyside6
"%VENV%\Scripts\python.exe" -m pip install --upgrade pip --quiet
if errorlevel 1 goto hata
"%VENV%\Scripts\python.exe" -m pip install pyinstaller pyside6 --quiet
if errorlevel 1 goto hata
echo       Paketler hazir.

:: ---- 3. Calistiran varsa kapat ----
echo.
echo [3/4] Calisan panel kapatiliyor (varsa)...
taskkill /f /im DesktopPanel.exe >nul 2>&1

:: ---- 4. PyInstaller ----
echo.
echo [4/4] exe olusturuluyor...
"%VENV%\Scripts\python.exe" -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --onefile ^
  --noconsole ^
  --name DesktopPanel ^
  --icon panel_icon.ico ^
  --add-data "panel_icon.png;." ^
  --hidden-import PySide6.QtMultimedia ^
  --hidden-import PySide6.QtMultimediaWidgets ^
  --collect-data PySide6 ^
  --exclude-module numpy ^
  --exclude-module matplotlib ^
  --exclude-module PIL ^
  desktop_panel.py
if errorlevel 1 goto hata

echo.
echo ============================================================
echo   Hazir: %~dp0dist\DesktopPanel.exe
echo ============================================================
echo.
echo NOT: Ilk calistirmada kullanicinin bilgisayarina PySide6
echo      otomatik kurulacak (internet gerekli, bir kez yapilir).
echo      Kurulum bittikten sonra panel normal baslar.
echo.
echo      Ilk calistirmadan sonra tepsi simgesinden
echo      "Windows ile baslat"i yeniden isaretle.
echo.
echo      .venv_build klasoru sadece derleme icindir,
echo      dist\ klasorunu dagitmak yeterli.
echo.
pause
exit /b 0

:hata
echo.
echo ============================================================
echo   HATA: Yukaridaki mesaji kontrol et.
echo ============================================================
pause
exit /b 1

@echo off
REM Doble clic: actualiza el bot y deja todo funcionando (cuenta DEMO).
cd /d "%~dp0"
echo Actualizando el bot...
git pull --ff-only
if errorlevel 1 echo No se pudo actualizar; se usa la version actual.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_bot.ps1"
echo.
pause

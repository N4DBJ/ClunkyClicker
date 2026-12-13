@echo off
REM Rebuilds ClunkyClicker.exe in this folder. Temporary build files go to %TEMP% and are removed.
REM Close ClunkyClicker first (right-click the tray icon > Exit), or the old exe can't be replaced.
cd /d "%~dp0"
python -m pip install --user --quiet --upgrade pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --name ClunkyClicker --icon "%~dp0clunkyclicker.ico" --add-data "%~dp0clunkyclicker.ico;." --distpath "%~dp0." --workpath "%TEMP%\cc_build" --specpath "%TEMP%\cc_build" clunkyclicker.pyw
rmdir /s /q "%TEMP%\cc_build" 2>nul
if exist "%~dp0__pycache__" rmdir /s /q "%~dp0__pycache__"
echo.
echo Done: %~dp0ClunkyClicker.exe
pause

@echo off
REM Rebuilds ClunkyClicker.exe in this folder. Temporary build files go to %TEMP% and are removed.
REM The icon and README.html (user guide) are bundled inside the exe.
cd /d "%~dp0"
REM Ask a running ClunkyClicker (v1.2+) to save its stats and exit, so the exe can be replaced.
if exist ClunkyClicker.exe (
  start "" /wait ClunkyClicker.exe --exit
  timeout /t 3 /nobreak >nul
)
python -m pip install --user --quiet --upgrade pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --name ClunkyClicker --icon "%~dp0clunkyclicker.ico" --add-data "%~dp0clunkyclicker.ico;." --add-data "%~dp0README.html;." --distpath "%~dp0." --workpath "%TEMP%\cc_build" --specpath "%TEMP%\cc_build" clunkyclicker.pyw
rmdir /s /q "%TEMP%\cc_build" 2>nul
if exist "%~dp0__pycache__" rmdir /s /q "%~dp0__pycache__"
echo.
echo Done: %~dp0ClunkyClicker.exe
echo Start it again (or sign out/in if "Start with Windows" is on).
pause

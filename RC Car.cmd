@echo off
rem Starts the RC car app and repairs the desktop icon. Use this if the icon stops working
rem (for example after Python was updated). Normally just use the desktop icon.
cd /d "%~dp0"
set "PY="
for /d %%D in ("%SystemDrive%\Python3*" "%LocalAppData%\Programs\Python\Python3*" "%LocalAppData%\Python\pythoncore-3*") do if exist "%%~D\pythonw.exe" set "PY=%%~D"
if not defined PY for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY if exist "%%~dpPpythonw.exe" set "PY=%%~dpP"
if not defined PY (
  echo Python is not installed. Get it from https://www.python.org/downloads/ then try again.
  pause
  exit /b 1
)
"%PY%\python.exe" launch.py --install
if errorlevel 1 pause
start "" "%PY%\pythonw.exe" launch.py

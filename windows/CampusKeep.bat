@echo off
setlocal
cd /d "%~dp0\.."
set "PYTHONPATH=%CD%\src;%CD%"
python windows\desktop_app.py %*

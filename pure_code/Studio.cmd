@echo off
cd /d "%~dp0"
python -c "import urllib.request as u; assert u.urlopen('http://127.0.0.1:18754/templates',timeout=2).status==200" 2>nul
if not errorlevel 1 (
 start "" http://127.0.0.1:18754/
 exit /b
)
python panel.py
pause

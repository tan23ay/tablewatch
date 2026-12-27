@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Installing, this happens once...
  py -3 -m venv .venv || python -m venv .venv || goto nopython
  .venv\Scripts\python -m pip install -q -r requirements.txt || goto failed
)
if not exist connector.json .venv\Scripts\python connector.py setup
.venv\Scripts\python connector.py run
pause
exit /b
:nopython
echo Python is missing. Install it from python.org, then run this again.
pause
exit /b 1
:failed
echo The install did not finish. Check the internet connection and run this again.
rmdir /s /q .venv
pause
exit /b 1

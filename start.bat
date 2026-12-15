@echo off
setlocal
cd /d "%~dp0"
set "VPY=.venv\Scripts\python.exe"
if exist "%VPY%" goto dependencies
py -3 -c "import sys; assert sys.version_info >= (3,10)" >nul 2>&1
if not errorlevel 1 goto create_py
python -c "import sys; assert sys.version_info >= (3,10)" >nul 2>&1
if not errorlevel 1 goto create_python
echo Python 3.10 or newer is required. Installing Python 3.12 using winget...
where winget >nul 2>&1
if errorlevel 1 goto missing
winget install --id Python.Python.3.12 --exact --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto missing
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
  "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" -m venv .venv
  if errorlevel 1 goto failed
  goto dependencies
)
echo Python installed. Close this window and run start.bat again to refresh PATH.
pause
exit /b 0
:create_py
py -3 -m venv .venv
if errorlevel 1 goto failed
goto dependencies
:create_python
python -m venv .venv
if errorlevel 1 goto failed
:dependencies
"%VPY%" -c "import hashlib,pathlib,importlib.util; p=pathlib.Path('.venv/requirements.sha256'); assert p.exists() and p.read_text()==hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest(); assert all(importlib.util.find_spec(x) for x in ('django','mpremote','serial','esptool'))" >nul 2>&1
if not errorlevel 1 goto launch
echo Installing ESPeditor dependencies...
"%VPY%" -m pip install -r requirements.txt
if errorlevel 1 goto failed
"%VPY%" -c "import hashlib,pathlib; pathlib.Path('.venv/requirements.sha256').write_text(hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest())"
if errorlevel 1 goto failed
:launch
echo Starting ESPeditor at http://127.0.0.1:8000
"%VPY%" launch.py
if errorlevel 1 goto failed
exit /b 0
:missing
echo Install Python from https://www.python.org/downloads/ and run start.bat again.
:failed
echo ESPeditor setup or launch failed. See the error above.
pause
exit /b 1

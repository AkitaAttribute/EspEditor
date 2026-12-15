@echo off
setlocal
cd /d "%~dp0"
set "PATH=%USERPROFILE%\.cargo\bin;%CD%\.native\tools;%PATH%"
where rustup >nul 2>&1
if not errorlevel 1 goto tools
echo Installing Rustup...
winget install --id Rustlang.Rustup --exact --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto failed
where rustup >nul 2>&1
if errorlevel 1 goto failed
:tools
if not exist ".native\tools" mkdir ".native\tools"
where espup >nul 2>&1
if not errorlevel 1 goto compiler
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; Invoke-WebRequest 'https://github.com/esp-rs/espup/releases/latest/download/espup-x86_64-pc-windows-msvc.exe' -OutFile '.native\tools\espup.exe'"
if errorlevel 1 goto failed
:compiler
rustup run esp rustc --version >nul 2>&1
if not errorlevel 1 goto flasher
espup install --targets esp32s3
if errorlevel 1 goto failed
:flasher
where espflash >nul 2>&1
if not errorlevel 1 goto done
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $r=Invoke-RestMethod 'https://api.github.com/repos/esp-rs/espflash/releases/latest'; $a=$r.assets | Where-Object {$_.name -eq 'espflash-x86_64-pc-windows-msvc.zip'} | Select-Object -First 1; if(!$a){throw 'Windows espflash asset not found'}; Invoke-WebRequest $a.browser_download_url -OutFile '.native\tools\espflash.zip'; Expand-Archive '.native\tools\espflash.zip' '.native\tools' -Force; Remove-Item '.native\tools\espflash.zip'"
if errorlevel 1 goto failed
:done
espflash --version
if errorlevel 1 goto failed
echo Rust toolchain ready. Return to ESPeditor and click Check toolchain.
pause
exit /b 0
:failed
echo Rust setup failed. See output above. Windows x64 and internet access are required.
pause
exit /b 1

@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Get it from https://www.python.org/downloads/ and run this again.
  pause
  exit /b 1
)
py -3 -c "import soco, PIL, requests, truststore" >nul 2>nul
if errorlevel 1 (
  echo Installing what SonosGlow needs...
  py -3 -m pip install --quiet --disable-pip-version-check soco pillow requests truststore
  if errorlevel 1 (
    echo Could not install the pieces SonosGlow needs. Check the message above.
    pause
    exit /b 1
  )
)
rem pyw runs SonosGlow without this window. Problems go to %APPDATA%\sonosglow.log
start "" pyw -3 sonosglow.py %*

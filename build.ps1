# Builds dist\SonosGlow.exe and dist\SonosGlow.streamDeckPlugin.
# Needs Python 3 with: pip install pyinstaller soco pillow requests truststore
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
py -3 -m PyInstaller --noconfirm --clean --onefile --windowed --name SonosGlow `
  --icon assets\sonosglow.ico --add-data "assets\sonosglow.ico;assets" --add-data "assets\logo.png;assets" --add-data "assets\logo-small.png;assets" `
  --collect-submodules soco sonosglow.py
$plugin = "dist\SonosGlow.streamDeckPlugin"
if (Test-Path $plugin) { Remove-Item $plugin }
py -3 -c "import sys,zipfile,os;s,o=sys.argv[1],sys.argv[2];z=zipfile.ZipFile(o,'w',zipfile.ZIP_DEFLATED);[z.write(os.path.join(r,f),os.path.relpath(os.path.join(r,f),s).replace(os.sep,'/')) for r,_,fs in os.walk(s) for f in fs];z.close()" streamdeck $plugin
Get-ChildItem dist | Select-Object Name, Length

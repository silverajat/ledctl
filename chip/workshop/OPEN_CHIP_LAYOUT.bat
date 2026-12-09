@echo off
rem Open the finished chip layout (GDS) in KLayout with the SkyWater layer colours
set KL=%APPDATA%\KLayout\klayout_app.exe
if not exist "%KL%" set KL=%ProgramFiles%\KLayout\klayout_app.exe
start "" "%KL%" -ne -l "%~dp0..\layout\sky130.lyp" "%~dp0..\layout\tt_um_silverajat_ledctl_pixel.gds"

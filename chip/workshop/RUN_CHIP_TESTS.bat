@echo off
rem Simulate the chip: the 7 cocotb tests in test\test.py on Icarus Verilog, then open the waveform
if not exist "%USERPROFILE%\oss-cad-suite\environment.bat" (echo OSS CAD Suite not found in %USERPROFILE%\oss-cad-suite & pause & exit /b 1)
call "%USERPROFILE%\oss-cad-suite\environment.bat"
cd /d "%~dp0..\test"
py -3 run_tests.py %*
if exist tb.fst start "" gtkwave tb.fst tb.gtkw
pause

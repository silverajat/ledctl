@echo off
rem lights: music show (the light bench must be running)
curl -s -X POST http://localhost:8766/api -d "{\"mode\":\"music\"}" >nul && echo Lights: music mode || echo The light bench is not running
timeout /t 2 >nul

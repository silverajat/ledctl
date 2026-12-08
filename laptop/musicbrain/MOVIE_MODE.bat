@echo off
rem lights: movie mode (the light bench must be running)
curl -s -X POST http://localhost:8766/api -d "{\"mode\":\"cinema\"}" >nul && echo Lights: movie mode || echo The light bench is not running
timeout /t 2 >nul

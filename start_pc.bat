@echo off
rem Double-click to start the whole IoT server on this PC
powershell -NoProfile -ExecutionPolicy Bypass -NoExit -File "%~dp0start_pc.ps1"

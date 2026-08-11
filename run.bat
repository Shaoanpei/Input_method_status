@echo off
REM 启动输入法状态悬浮指示器（双击运行）
cd /d "%~dp0"
start "" pythonw.exe ime_status.py

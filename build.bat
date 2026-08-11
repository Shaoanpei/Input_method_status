@echo off
REM 打包为单文件 exe（需要已安装 pyinstaller）
cd /d "%~dp0"
pyinstaller -F -w ime_status.py --noconfirm --clean
echo.
echo 打包完成，输出: dist\ime_status.exe
pause

@echo off
cd /d "%~dp0"
python -m boss_librarian %*
if errorlevel 1 pause

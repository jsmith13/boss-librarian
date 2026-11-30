@echo off
setlocal
cd /d "%~dp0"
set "LIBRARIAN_PYTHON=python"
if exist "%USERPROFILE%\miniconda3\python.exe" set "LIBRARIAN_PYTHON=%USERPROFILE%\miniconda3\python.exe"
if exist "%~dp0.venv\Scripts\python.exe" set "LIBRARIAN_PYTHON=%~dp0.venv\Scripts\python.exe"
"%LIBRARIAN_PYTHON%" -m boss_librarian %*
set "LIBRARIAN_RESULT=%ERRORLEVEL%"
if not "%LIBRARIAN_RESULT%"=="0" pause
exit /b %LIBRARIAN_RESULT%

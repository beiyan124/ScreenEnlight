@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo.
  echo [X] python not found in PATH.
  echo     Install Python 3.9+ from python.org ^(tkinter included^).
  echo.
  pause
  exit /b 1
)

python -c "import tkinter" >nul 2>nul
if errorlevel 1 (
  echo.
  echo [X] This python has no tkinter, the window cannot start.
  echo     Use the official python.org build, or try:  py -3 -m app.main
  echo.
  pause
  exit /b 1
)

set ARG=%~1
if "%ARG%"=="" goto gui
if "%ARG:~0,1%"=="-" goto gui
goto console

:gui
where pythonw >nul 2>nul
if errorlevel 1 goto console
start "" pythonw -m app.main %*
exit /b 0

:console
python -m app.main %*
set RC=%ERRORLEVEL%
if not "%RC%"=="0" pause
exit /b %RC%

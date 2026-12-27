@echo off
setlocal
pushd "%~dp0" || exit /b 1

echo Discord Security Bot
echo.

if not exist ".env" (
    copy /y ".env.example" ".env" >nul
    if errorlevel 1 goto env_error
    echo Created .env. Open it, replace YOUR_DISCORD_BOT_TOKEN, then run this file again.
    goto success
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating the Python environment...
    call :create_environment
    if errorlevel 1 goto python_error
)

echo Checking dependencies...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto dependency_error

echo Starting the bot. Press Ctrl+C to stop.
echo.
".venv\Scripts\python.exe" -X utf8 main.py
if errorlevel 1 goto bot_error
goto success

:create_environment
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if not errorlevel 1 (
    py -3 -m venv .venv
    exit /b
)
python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 exit /b 1
python -m venv .venv
exit /b

:env_error
echo Could not create .env. Check that .env.example exists and this folder is writable.
goto failed

:python_error
echo Could not create the Python environment. Install Python 3.11 or newer and enable Add Python to PATH.
goto failed

:dependency_error
echo Dependency installation failed. Check the pip message above and your internet connection.
goto failed

:bot_error
echo.
echo The bot could not start. Check the error above.

:failed
echo.
pause
popd
exit /b 1

:success
echo.
pause
popd
exit /b 0

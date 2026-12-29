@echo off
rem Starts Market Playground on this computer and opens it in your browser.
cd /d "%~dp0"
where python >nul 2>nul
if %errorlevel%==0 (
    python tools\serve.py --open
) else (
    where py >nul 2>nul
    if errorlevel 1 (
        echo Market Playground needs Python 3.10 or newer.
        echo Get it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
        pause
        exit /b 1
    )
    py -3 tools\serve.py --open
)
if errorlevel 1 pause

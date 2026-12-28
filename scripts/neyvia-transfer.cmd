@echo off
setlocal
set "TOOL_DIR=%~dp0"
set "PROJECT_ROOT=%TOOL_DIR%.."

rem The Python this checkout was installed with, then the one on this PC.
set "TOOL_PYTHON=%PROJECT_ROOT%\.venv\Scripts\python.exe"
if not exist "%TOOL_PYTHON%" set "TOOL_PYTHON=python"
set "TOOL_PATH=%PROJECT_ROOT%\src"
if defined PYTHONPATH set "TOOL_PATH=%TOOL_PATH%;%PYTHONPATH%"
set "PYTHONPATH=%TOOL_PATH%"

rem -P: a random.py in the folder this is started from is not mistaken for Python's own.
"%TOOL_PYTHON%" -P -m grant_agent.nas_transfer %*
exit /b %errorlevel%

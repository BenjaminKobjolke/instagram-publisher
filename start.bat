@echo off
setlocal
uv run --project "%~dp0." instagram-publisher %*
exit /b %ERRORLEVEL%

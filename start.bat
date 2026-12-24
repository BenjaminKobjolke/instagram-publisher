@echo off
setlocal
REM uv treats backslashes in --env-file as escapes, so pass forward slashes.
set "ROOT=%~dp0"
set "ROOT=%ROOT:\=/%"
uv run --project "%ROOT%" --env-file "%ROOT%.env" instagram-publisher %*
exit /b %ERRORLEVEL%

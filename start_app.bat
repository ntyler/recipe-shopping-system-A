@echo off

cd /d "%~dp0"

echo Starting shopping app with Waitress...

set SHOPPING_APP_PORT=5083
set SHOPPING_APP_ENV=development
if not defined SHOPPING_APP_PYTHON_EXE if exist "%~dp0.venv\Scripts\python.exe" set "SHOPPING_APP_PYTHON_EXE=%~dp0.venv\Scripts\python.exe"
if not defined SHOPPING_APP_PYTHON_EXE set "SHOPPING_APP_PYTHON_EXE=C:\Python39\python.exe"
set OPENAI_RECIPE_MODEL=gpt-4o-mini
set OPENAI_MENU_MODEL=gpt-5.5
set OPENAI_VISION_MODEL=gpt-5.5
call :load_user_env SHOPPING_APP_ENV
call :load_user_env SHOPPING_APP_SECRET_KEY
call :load_user_env SHOPPING_APP_SMTP_HOST
call :load_user_env SHOPPING_APP_SMTP_PORT
call :load_user_env SHOPPING_APP_SMTP_USERNAME
call :load_user_env SHOPPING_APP_SMTP_PASSWORD
call :load_user_env SHOPPING_APP_SMTP_FROM_EMAIL
call :load_user_env SHOPPING_APP_SMTP_FROM_NAME
call :load_user_env SHOPPING_APP_SMTP_USE_TLS
call :load_user_env SHOPPING_APP_PASSWORD_RESET_BASE_URL
call :load_user_env SHOPPING_APP_ACCOUNT_LINK_BASE_URL
call :load_user_env SHOPPING_APP_SHOPPER_BASE_URL
call :load_user_env SHOPPING_APP_OPEN_BROWSER
call :load_user_env REDIS_URL
call :load_user_env JOB_QUEUE_THREAD_FALLBACK
call :load_user_env WORKER_QUEUES
if exist local_env.bat call local_env.bat
if not defined JOB_QUEUE_THREAD_FALLBACK set JOB_QUEUE_THREAD_FALLBACK=0
set PRODUCT_SEARCH_WORKERS=2
set PRODUCT_DETAIL_LIMIT_PER_STORE=4
set PRODUCT_AI_ANALYSIS_LIMIT_PER_STORE=2
set PRODUCT_FINAL_SELECTION_CANDIDATES=96
set PRODUCT_AI_BROWSER_WAIT_SECONDS=4
if /I "%SHOPPING_APP_OPEN_BROWSER%"=="false" goto :skip_open_browser
start http://127.0.0.1:%SHOPPING_APP_PORT%
:skip_open_browser

if not exist "%SHOPPING_APP_PYTHON_EXE%" (
    echo Required Python executable not found: %SHOPPING_APP_PYTHON_EXE%
    exit /b 1
)

if /I "%SHOPPING_APP_ENV%"=="development" if "%SHOPPING_APP_START_WORKER%"=="1" if defined REDIS_URL (
    start "" /b "%SHOPPING_APP_PYTHON_EXE%" -u worker.py --local
)
"%SHOPPING_APP_PYTHON_EXE%" app.py
goto :eof

:load_user_env
for /f "tokens=2,*" %%A in ('reg query HKCU\Environment /v %~1 2^>nul') do set "%~1=%%B"
goto :eof

@echo off
setlocal EnableExtensions
set "SCRIPT_DIR=%~dp0"
set "VENV_DIR=%SCRIPT_DIR%.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"

call :check_venv
if errorlevel 1 (
    echo [setup] .venv missing or unhealthy; running install.py --repair...
    call :run_installer
    if errorlevel 1 exit /b 1
    call :check_venv
    if errorlevel 1 (
        echo [error] .venv is still unhealthy after install.py --repair.
        exit /b 1
    )
)

set "PYTHONPATH=%SCRIPT_DIR%;%PYTHONPATH%"
"%VENV_PY%" -m ass2pgs_app %*
exit /b %errorlevel%

:check_venv
if not exist "%VENV_PY%" exit /b 1
setlocal
set "PYTHONPATH=%SCRIPT_DIR%;%PYTHONPATH%"
"%VENV_PY%" -c "import importlib.util, pathlib, sys; assert (3, 12) <= sys.version_info[:2] < (3, 15); assert pathlib.Path(sys.prefix).resolve() == pathlib.Path(sys.argv[1]).resolve(); qt = 'PySide6' if importlib.util.find_spec('PySide6') else 'PyQt6'; [__import__(m) for m in (qt, 'SUPer', 'brule', 'piliq', 'scenaristream', 'PIL', 'numpy', 'cv2', 'ass2pgs', 'ass2pgs_app')]" "%VENV_DIR%" >nul 2>&1
set "CHK_RC=%errorlevel%"
endlocal & exit /b %CHK_RC%

:run_installer
where py >nul 2>&1
if not errorlevel 1 (
    for %%V in (3.12 3.13 3.14) do (
        py -%%V -c "import sys; raise SystemExit(0 if (3, 12) <= sys.version_info[:2] < (3, 15) else 1)" >nul 2>&1
        if not errorlevel 1 (
            py -%%V "%SCRIPT_DIR%install.py" --repair
            exit /b %errorlevel%
        )
    )
)
where python >nul 2>&1
if not errorlevel 1 (
    python -c "import sys; raise SystemExit(0 if (3, 12) <= sys.version_info[:2] < (3, 15) else 1)" >nul 2>&1
    if not errorlevel 1 (
        python "%SCRIPT_DIR%install.py" --repair
        exit /b %errorlevel%
    )
)
echo [error] No supported Python interpreter (3.12-3.14, >=3.12,<3.15) found on PATH.
exit /b 1

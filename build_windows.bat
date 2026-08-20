@echo off
setlocal
cd /d "%~dp0"
python -c "import tkinter as tk; root=tk.Tk(); root.destroy(); print('Tkinter OK')" || (
  echo.
  echo Tkinter startup failed. Please reinstall or repair Python and make sure Tcl/Tk is installed.
  echo A broken local Python/Tcl installation will produce an exe that opens with no usable window.
  pause
  exit /b 1
)
pyinstaller -y --clean WHU-HPC-Desktop.spec
echo.
echo Build finished: dist\WHU-HPC-Desktop\WHU-HPC-Desktop.exe
pause

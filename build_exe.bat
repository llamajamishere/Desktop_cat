@echo off
REM Optional: builds a single DesktopCat.exe (no Python needed to run it afterwards)
cd /d "%~dp0"
python -m pip install --user pyinstaller -r requirements.txt
python -m PyInstaller --noconsole --onefile --name DesktopCat --icon cat.ico --add-data "cat_assets;cat_assets" --add-data "cat.ico;." desktop_cat.py
echo.
echo Done! Your exe is in the "dist" folder.
pause

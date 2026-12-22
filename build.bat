@echo off
rem Builds FischMacro.exe from this folder (needs Python 3.14)
cd /d "%~dp0"
python -m pip install -r requirements.txt || exit /b 1
python -m PyInstaller --onefile --windowed --name FischMacro --icon "%~dp0assets\icon.ico" --add-data "%~dp0rods.json;." --add-data "%~dp0catch_data.json;." --add-data "%~dp0fish_locations.json;." --add-data "%~dp0assets;assets" --hidden-import fisch_autocal --hidden-import fisch_reel --hidden-import fisch_theme --hidden-import fisch_fishdex --hidden-import fisch_precise --hidden-import fisch_hop --collect-all winrt --collect-all customtkinter --distpath . --workpath build --specpath build --noconfirm fisch_macro_app.py

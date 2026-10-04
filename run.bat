@echo off
cd /d "%~dp0"
python -m pip install -U -q -r requirements.txt
python app.py

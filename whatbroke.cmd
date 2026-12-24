@echo off
rem Windows starter
where py >nul 2>nul
if errorlevel 1 (python "%~dp0whatbroke.py" %*) else (py -3 "%~dp0whatbroke.py" %*)

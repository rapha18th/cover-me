@echo off
rem Cover Me on Windows: cover watch | cascade | move | race | cut | door
set DO_NOT_TRACK=1
python "%~dp0tools\cover.py" %*

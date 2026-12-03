@echo off
rem Dois cliques: gera os cortes das gravacoes novas da pasta configurada.
rem Arrastar videos para cima deste arquivo: gera os cortes so desses videos.
title lol-clipper
cd /d "%~dp0"
call .venv\Scripts\activate.bat
python -m lol_clipper cortar %*
pause

@echo off
rem Abre o painel do lol-clipper no navegador. Feche esta janela para desligar o painel.
rem Para abrir pelo celular na mesma rede Wi-Fi: painel.bat --rede
title lol-clipper painel
cd /d "%~dp0"
call .venv\Scripts\activate.bat
python -m lol_clipper painel %*
pause

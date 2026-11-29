@echo off
rem Solo Render: busca os pedidos de foto no Solo Bot e roda o ComfyUI deste PC.
rem Usa o Python do venv do ComfyUI (ja tem o Pillow). Log em %LOCALAPPDATA%\Solo\Render\render.log
title Solo Render
cd /d "%~dp0"
set PYTHONUTF8=1
set PY=C:\JEFFERSON\IA\ComfyUI\venv\Scripts\python.exe
if not exist "%PY%" set PY=python
"%PY%" agente.py %*
if errorlevel 1 pause

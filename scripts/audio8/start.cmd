@echo off
REM 启动 Audio8 推理服务（独立 Python 3.11 环境，不进主项目 .venv）。
REM 模型加载约 3 秒，之后每 5 秒音频约 3 秒出结果。
cd /d "%~dp0..\.."
"C:\audio8\.venv\Scripts\python.exe" scripts\audio8\server.py --model-dir models\audio8 --port 9880

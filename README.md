# AI Shift Handoff Assistant

A self-hosted web application that converts raw shift notes into structured handoff reports using local LLM inference on AWS EC2.

## Architecture
- **Frontend:** Vanilla HTML/CSS/JavaScript served directly by FastAPI
- **Backend:** FastAPI (`app.py`) exposing `/api/handoff`
- **Inference Engine:** Ollama (`qwen2.5:0.5b`) running locally on `127.0.0.1:11434`

## Setup & Run
```bash
pip install -r requirements.txt
ollama pull qwen2.5:0.5b
uvicorn app:app --host 0.0.0.0 --port 8000

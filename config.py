"""Runtime settings, read from environment variables (see .env.example).

Nothing secret is hard-coded here: real values live in /home/ubuntu/handoff-app/.env
on the server, which is excluded from Git.
"""
import os

# Private vLLM server (bound to 127.0.0.1 on the EC2 host, never exposed publicly).
VLLM_BASE_URL = os.getenv("VLLM_BASE_URL", "http://127.0.0.1:8001/v1")
VLLM_MODEL = os.getenv("VLLM_MODEL", "Qwen/Qwen2.5-1.5B-Instruct")
VLLM_API_KEY = os.getenv("VLLM_API_KEY", "")  # must match vLLM's --api-key
VLLM_TIMEOUT_SECONDS = float(os.getenv("VLLM_TIMEOUT_SECONDS", "300"))
VLLM_MAX_TOKENS = int(os.getenv("VLLM_MAX_TOKENS", "300"))

# SQLite database file. It sits on the instance's EBS disk, so it survives
# application and instance restarts, and it is never served over HTTP.
DB_PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "handoff.db"))

# Session lifetime in hours.
SESSION_HOURS = int(os.getenv("SESSION_HOURS", "12"))

# Set to "1" only if the app is served over HTTPS.
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "0") == "1"

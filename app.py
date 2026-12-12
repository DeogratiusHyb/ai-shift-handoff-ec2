from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
import httpx

app = FastAPI(title="AI Shift Handoff Assistant")

OLLAMA_URL = "http://127.0.0.1:11434/v1/chat/completions"
MODEL_NAME = "qwen2.5:0.5b"

class ShiftInput(BaseModel):
    shift_name: str
    raw_notes: str

@app.get("/", response_class=HTMLResponse)
async def serve_ui():
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>AI Shift Handoff Assistant</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; background: #0f172a; color: #f8fafc; max-width: 760px; margin: 40px auto; padding: 0 20px; }
    h1 { color: #38bdf8; margin-bottom: 6px; }
    p.sub { color: #94a3b8; margin-top: 0; margin-bottom: 24px; }
    label { display: block; font-weight: 600; margin-bottom: 6px; color: #cbd5e1; }
    input, textarea { width: 100%; box-sizing: border-box; background: #1e293b; border: 1px solid #334155; color: #f8fafc; border-radius: 8px; padding: 12px; font-size: 15px; margin-bottom: 16px; }
    button { background: #0284c7; color: white; border: none; padding: 12px 20px; font-size: 16px; font-weight: 600; border-radius: 8px; cursor: pointer; }
    button:hover { background: #0369a1; }
    button:disabled { background: #475569; cursor: not-allowed; }
    .output { background: #1e293b; border: 1px solid #334155; border-radius: 8px; padding: 18px; margin-top: 24px; white-space: pre-wrap; line-height: 1.6; display: none; }
  </style>
</head>
<body>
  <h1>AI Shift Handoff Assistant</h1>
  <p class="sub">Powered by Qwen 2.5 (0.5B) running locally on AWS EC2</p>
  <label for="shift">Shift / Role</label>
  <input id="shift" type="text" placeholder="e.g., Overnight Cashier (8 PM – 6 AM)" value="Overnight Shift (8 PM – 6 AM)" />
  <label for="notes">Raw Shift Notes</label>
  <textarea id="notes" rows="6" placeholder="Enter raw notes: register closeout, fuel tank readings, restocking, customer incidents, pending tasks..."></textarea>
  <button id="btn" onclick="generateHandoff()">Generate Handoff Report</button>
  <div id="result" class="output"></div>
  <script>
    async function generateHandoff() {
      const btn = document.getElementById('btn');
      const result = document.getElementById('result');
      const shift_name = document.getElementById('shift').value.trim();
      const raw_notes = document.getElementById('notes').value.trim();
      if (!raw_notes) return alert('Please enter your shift notes first.');
      btn.disabled = true;
      btn.textContent = 'Generating summary...';
      result.style.display = 'block';
      result.textContent = 'Analyzing shift notes...';
      try {
        const res = await fetch('/api/handoff', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ shift_name, raw_notes })
        });
        const data = await res.json();
        result.textContent = data.summary || data.detail || 'No response received.';
      } catch (err) {
        result.textContent = 'Error: ' + err.message;
      } finally {
        btn.disabled = false;
        btn.textContent = 'Generate Handoff Report';
      }
    }
  </script>
</body>
</html>"""

@app.post("/api/handoff")
async def create_handoff(payload: ShiftInput):
    system_prompt = (
        "You are an operations assistant creating a concise, clear shift handoff report "
        "for the incoming team. Organize the notes into three short sections: "
        "1) Completed Tasks, 2) Issues / Alerts, and 3) Action Items for Next Shift."
    )
    user_prompt = f"Shift: {payload.shift_name}\nRaw Notes:\n{payload.raw_notes}"
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                OLLAMA_URL,
                json={
                    "model": MODEL_NAME,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0.3,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            return {"summary": data["choices"][0]["message"]["content"]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Inference error: {str(e)}")

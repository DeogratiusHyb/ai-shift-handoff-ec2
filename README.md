# AI Shift Handoff Assistant

CSC/DA/AI 410/510 Fall 2026 · Take-home final project · Deogratius Nshimiyimana (GitHub: `DeogratiusHyb`)

A cloud web app where a shift worker signs in, pastes rough end-of-shift notes, and gets a structured handoff report from an open-weight model (`Qwen/Qwen2.5-1.5B-Instruct`) served privately by **vLLM** on AWS EC2. Reports are saved per user in a database and can be reopened later.

---

## 1. Proposal

**User.** My user is an overnight cashier at a gas station or convenience store who has to hand the store over to the morning shift.

**What they are trying to do.** At the end of the shift, they need to tell the next person what got done, what went wrong, and what still needs attention, like a short cash drawer, a broken pump, or a delivery coming in.

**What makes it difficult today.** By 6 AM the cashier is tired, so the handoff usually ends up as a few messy lines in a notebook or a quick verbal update. Important things get missed, and there's no easy way to look back at what happened on an earlier shift. A store also doesn't have its own server or IT person to run an AI model, which is why this project runs the model in the cloud instead.

**Example walkthrough.**
1. The cashier signs in on the store's shared PC or their phone at `http://<APP_PUBLIC_IP>:8000`.
2. They paste their notes:
   > Closed register 2 at 5:50, drawer was $12 short, recounted twice. Restocked cigarettes and coffee cups. Pump 4 card reader keeps declining cards, called service line, ticket 88412, tech coming tomorrow. Ice machine leaking a little. Need to order more 20oz lids.
3. The app sends the notes to the private model, which returns three sections: **1) Completed Tasks** (register 2 closed and recounted, restocking), **2) Issues / Alerts** (drawer $12 short, pump 4 card reader, ice machine leak), **3) Action Items for Next Shift** (meet the pump technician with ticket 88412, watch the ice machine, order 20 oz lids).
4. The cashier checks the report against their notes, clicks **Save report**, and logs out. The morning manager (or the cashier on their next shift) signs in and reopens it from **My saved reports**.

**Cloud resources this depends on, and why.**

| Resource | Capability it provides | Without it |
|---|---|---|
| EC2 instance (compute + RAM) | Runs the vLLM inference server and the web app 24/7 | A store PC or phone can't run an LLM server; the model would have to run on each worker's device |
| vLLM on EC2 (private, port 8001 on localhost) | An OpenAI-compatible model endpoint that only the app can call; the store's notes never go to a third-party AI service | Workers would paste store details into a public chatbot, with no access control |
| EBS volume holding the SQLite database | Durable storage of users, sessions and reports that survives app and instance restarts | Reports would live on whichever device wrote them and be lost when a shared PC is wiped |
| Public IP + security group | One address every shift can reach, with only port 8000 (and SSH) open | Each store would need to host and secure its own server |

---

## 2. Architecture

Everything runs on **one EC2 instance** (`m7i-flex.large`: 2 vCPUs, 8 GB RAM, Ubuntu 24.04, free-plan eligible). Only the FastAPI app listens on a public interface.

```mermaid
flowchart LR
    B["User's browser<br/>(anywhere on the internet)"] -- "HTTP :8000<br/>(only public endpoint)" --> A
    subgraph EC2["AWS EC2 instance (m7i-flex.large, Ubuntu 24.04) — security group allows 22 and 8000 only"]
        A["FastAPI app (uvicorn, 0.0.0.0:8000)<br/>• sign-in, sessions, roles<br/>• admin user management<br/>• save / retrieve reports"]
        V["vLLM OpenAI-compatible server<br/>127.0.0.1:8001 (+ API key)<br/>Qwen/Qwen2.5-1.5B-Instruct on CPU"]
        D[("SQLite database<br/>/home/ubuntu/handoff-app/handoff.db<br/>(EBS disk; not served over HTTP)")]
        A -- "POST /v1/chat/completions" --> V
        A -- "SQL (users, sessions, reports)" --> D
    end
```

Request path for one report: browser → `POST /api/handoff` (session cookie checked against the `sessions` table) → app calls `http://127.0.0.1:8001/v1/chat/completions` with the vLLM API key → vLLM generates on CPU → app returns the report → browser `POST /api/reports` → row saved with the owner's `user_id`.

**Endpoints a user can reach** (all on port 8000):

| Endpoint | Who |
|---|---|
| `GET /` (web UI), `POST /api/login`, `GET /healthz` | anyone |
| `GET /api/me`, `POST /api/logout`, `POST /api/handoff`, `GET/POST /api/reports`, `GET /api/reports/{id}` | signed-in users (reports: owner only) |
| `GET/POST /api/admin/users`, `DELETE /api/admin/users/{id}` | admin role only (others get `403`) |

**Not reachable from the internet:** vLLM (bound to `127.0.0.1`, port not in the security group, and requires an API key) and the database (a local file, no network port).

**How access control works.**
- Passwords are hashed with bcrypt. There is no self-registration: the first admin is created by a shell command; regular users only by the admin.
- Signing in creates a random session token, sent as an `HttpOnly`, `SameSite=Strict` cookie. Only its SHA-256 hash is stored in the `sessions` table.
- Every protected request looks the session up in the database. So **logout** (deletes the session row), **expiry**, and **account deletion** (deletes the user, their sessions and reports) take effect on the very next request.
- Roles are enforced on the server (`require_admin`), not just by hiding buttons.
- `GET /api/reports/{id}` returns `404` unless the report's `user_id` matches the signed-in user.

**Files**

| Path | Purpose |
|---|---|
| `app.py` | FastAPI app: auth, admin, model call, reports |
| `db.py` | SQLite schema and password hashing |
| `create_admin.py` | One-time admin setup command |
| `config.py` | Settings from environment variables |
| `static/index.html` | Web UI |
| `deploy/start_vllm.sh`, `deploy/vllm.service` | Private vLLM server as a systemd service |
| `deploy/fix_vllm_metadata.py` | Fixes the `vllm-cpu` package-name error (see Troubleshooting) |
| `deploy/handoff-app.service` | The web app as a systemd service |
| `.env.example` | Required settings, with placeholders for secrets |
| `scripts/verify.sh` | Runs all deployment checks and prints PASS/FAIL |
| `tests/test_app.py` | Automated tests of the workflow with vLLM stubbed out |

---

## 3. Deploy and run

### 3.1 Launch the instance
1. EC2 → Launch instance: **Ubuntu 24.04**, **m7i-flex.large** (free-plan eligible on accounts created after July 15, 2025), 30 GB gp3 disk, a key pair.
2. Security group inbound rules: **SSH 22** (preferably *My IP*), **Custom TCP 8000** from `0.0.0.0/0`. Do **not** open 8001.
3. SSH in (or use EC2 Instance Connect in the browser). Add swap as a safety margin for vLLM:
   ```bash
   sudo fallocate -l 8G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
   echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
   ```

### 3.2 Install the code and dependencies
```bash
sudo apt update && sudo apt install -y python3-venv git
git clone https://github.com/DeogratiusHyb/ai-shift-handoff-ec2.git /home/ubuntu/handoff-app
python3 -m venv /home/ubuntu/venv
/home/ubuntu/venv/bin/pip install -r /home/ubuntu/handoff-app/requirements.txt
/home/ubuntu/venv/bin/pip install vllm-cpu
bash /home/ubuntu/handoff-app/deploy/install_triton_cpu.sh   # vLLM on x86 CPUs needs triton-cpu
```

### 3.3 Configure
```bash
cd /home/ubuntu/handoff-app
cp .env.example .env
sed -i "s|<YOUR_RANDOM_VLLM_API_KEY>|$(openssl rand -hex 24)|" .env   # fills in a random secret
chmod 600 .env
```
Required settings (see `.env.example`): `VLLM_MODEL`, `VLLM_BASE_URL`, `VLLM_API_KEY=<YOUR_RANDOM_VLLM_API_KEY>`, `DB_PATH`, `VLLM_CPU_KVCACHE_SPACE`. The real `.env` stays on the server and is in `.gitignore`.

### 3.4 Deploy the model (vLLM) and the app as services
```bash
sudo cp deploy/vllm.service deploy/handoff-app.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now vllm          # first start downloads the model (~3 GB) and can take several minutes
journalctl -u vllm -f                     # wait for "Application startup complete", then Ctrl+C

# Check the private endpoint from the instance itself:
set -a; source .env; set +a
curl -s http://127.0.0.1:8001/v1/models -H "Authorization: Bearer $VLLM_API_KEY"

sudo systemctl enable --now handoff-app
```

### 3.5 Create the admin account (one time)
```bash
cd /home/ubuntu/handoff-app && set -a && source .env && set +a && /home/ubuntu/venv/bin/python create_admin.py
```
It prompts for the admin username and password and stores a bcrypt hash with role `admin`. Run it again and it reports that an admin already exists and exits.

### 3.6 Use it
Open `http://<APP_PUBLIC_IP>:8000`, sign in as the admin, create a regular user under **Manage users**, then sign in as that user in a different browser (or a private window).

### 3.7 Run the deployment checks
```bash
cd /home/ubuntu/handoff-app && bash scripts/verify.sh | tee verify-results.txt
```

### 3.8 Shut down (avoid charges)
- **Pause:** EC2 → Instances → select → **Instance state → Stop**. Stopped instances aren't billed for compute (the EBS disk still counts toward free-tier storage). The public IP changes when you start it again, unless you attach an Elastic IP.
- **Remove everything:** **Instance state → Terminate**. Then check **EC2 → Volumes**, **Snapshots** and **Elastic IPs** and delete anything left over (an unattached Elastic IP is billed).
- Optional: AWS Billing → Budgets → create a $5 budget alert.

---

## 4. Deployment checks and measurement

Run with `scripts/verify.sh` on the live instance (`m7i-flex.large`, model `Qwen/Qwen2.5-1.5B-Instruct`) on **2026-12-14 at 07:16 UTC**. The script signs in as the admin, creates a throwaway regular user (`verify_user_27221`) in a separate session, runs each step over HTTP against the deployed app, and restarts the app with `sudo systemctl restart handoff-app` partway through. Full output: `verify-results.txt` on the server.

| # | Check | Expected | Result |
|---|---|---|---|
| 1 | Admin signs in | 200 | PASS (200) |
| 2 | Admin creates regular user | 201 | PASS (201) |
| 3 | Regular user signs in, in a separate session | 200 | PASS (200) |
| 4 | Regular user generates a handoff report through vLLM | 200 | PASS (200) |
| 5 | Regular user saves the report | 201 | PASS (201) |
| 6 | Regular user logs out | 200 | PASS (200) |
| 7 | After logout, submitting new input requires login | 401 | PASS (401) |
| 8 | App restarted (`systemctl restart handoff-app`) and back up | 200 | PASS (200) |
| 9 | Regular user signs in again | 200 | PASS (200) |
| 10 | Regular user retrieves saved report #3 after the restart | 200 | PASS (200) |
| 11 | Regular user tries to create an account | 403 | PASS (403) |
| 12 | No account was created by that request | 0 new accounts | PASS (0) |
| 13 | Admin deletes the regular user | 200 | PASS (200) |
| 14 | Deleted user's existing session retrieves the report | 401 | PASS (401) |
| 15 | Fresh login with the deleted credentials | 401 | PASS (401) |

**Result: ALL CHECKS PASSED (15/15).**

The model endpoint is private: vLLM listens on `127.0.0.1:8001` only, the security group has no rule for port 8001, and every request needs the `VLLM_API_KEY`. From outside, `http://<APP_PUBLIC_IP>:8001/v1/models` does not connect.

Browser proof of the denied account creation: while signed in as the regular user, open DevTools → Console and run
```js
fetch('/api/admin/users',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'sneaky',password:'password123'})}).then(r=>r.status)
```
It returns `403`, and the admin's user list does not contain `sneaky`.

**Request trace.** Each model call writes one log line in the app (`journalctl -u handoff-app | grep "vLLM trace"`). The line for check #4 above:
```
Dec 14 07:18:00 ip-172-31-9-67 uvicorn[2692]: 2026-12-14 07:18:00,943 INFO handoff: vLLM trace: user=verify_user_27221 model=Qwen/Qwen2.5-1.5B-Instruct request_id=chatcmpl-ad7e77bd682809e4 prompt_tokens=365 completion_tokens=133 elapsed_ms=78639
```
- **Model:** `Qwen/Qwen2.5-1.5B-Instruct`, as reported by vLLM in its response.
- **What was measured:** `elapsed_ms` is wall-clock time inside the FastAPI process, from sending `POST http://127.0.0.1:8001/v1/chat/completions` to vLLM until the full (non-streamed) response arrived. It covers reading the 365-token prompt (system rules + one worked example + the notes) and generating all 133 output tokens on the instance's 2 vCPUs. It excludes browser-to-app network time; the script's own round trip from its curl call was 78.67 s, so the app and database added well under 0.1 s.
- **Observation:** **78.6 s for 133 generated tokens ≈ 1.7 tokens/s** on an `m7i-flex.large` (CPU only, vLLM `--enforce-eager`). A manual run through the browser earlier produced 63 tokens in 41.0 s (≈1.5 tokens/s), so time grows roughly with output length. For comparison, `Qwen2.5-0.5B-Instruct` took 12.1 s for 62 tokens but invented facts (see Known limitations).

**Design decision: what limits throughput at 20× load?** vLLM on the CPU. In the trace above, the model call took 78.6 s of a 78.67 s request; the session lookup and database insert took milliseconds. Generation is compute-bound at about 1.7 tokens/s on 2 vCPUs with no GPU, and vLLM is started with `--max-num-seqs 4`, so at most 4 requests are generated together, sharing the same 2 cores. If 20 users submitted at once, 16 would queue behind the first batch. With batches taking at least as long as one ~80 s request, the last users would wait several minutes and would hit the app's 300 s timeout (`VLLM_TIMEOUT_SECONDS`), getting "The model server is unavailable." Meanwhile the FastAPI app (async) and SQLite (WAL mode) would keep serving sign-ins and saved reports without trouble, because they are not the bottleneck. So the first thing to scale is inference: a GPU instance (e.g. `g4dn.xlarge`), or more vLLM instances behind the app, not the web tier. This evidence is also why the app shows "Generating (this can take a minute on CPU)…" and uses non-streamed responses with a long timeout.

---

## 5. Known limitations
- Plain HTTP on port 8000: passwords cross the network unencrypted. Production would put the app behind HTTPS (e.g. a load balancer with an ACM certificate) and set `COOKIE_SECURE=1`.
- One instance runs everything, so it is a single point of failure, and a small model can still misfile an item or add a detail. That's why the user reviews the report before saving.
- CPU inference is slow (see measurement); a GPU instance would be far faster but is not free-tier.
- The first deployment used a `t3.small` (2 GB RAM). vLLM could not fit: the warm-up crawled in swap and startup failed with *Available memory … (0.16/1.86 GiB) … is less than requested memory for kv (1.0 GiB)*. Resizing the same instance to `m7i-flex.large` (8 GB) fixed it.
- Model choice: `Qwen2.5-0.5B-Instruct` answered in about 12 s but kept inventing facts (for *"paid cleaner, 20$ shortage, bought plastic bags, bought printing papers"* it reported paid utility bills and a card left in the drawer), even with a stricter prompt and a worked example. The app now uses `Qwen2.5-1.5B-Instruct`, which follows the notes more closely at the cost of slower answers. The user still reviews each report before saving.

## 6. Troubleshooting
- **`vllm --version` → `PackageNotFoundError: No package metadata was found for vllm`.** The CPU wheel registers itself as `vllm-cpu`. Run `/home/ubuntu/venv/bin/python deploy/fix_vllm_metadata.py` (the service does this automatically on start).
- **`RuntimeError: vLLM on x86 CPUs requires Triton (triton-cpu)`.** The regular (GPU) `triton` package got installed. Run `bash deploy/install_triton_cpu.sh`, which swaps in the matching `triton-cpu` wheel.
- **`OSError: [Errno 98] Address already in use`.** Another program holds port 8001 or 8000 (on this host it was a leftover Ollama). Find it with `sudo ss -ltnp | grep -E "8000|8001"`, stop it, then restart the service.
- **vLLM killed / out of memory.** Lower `VLLM_CPU_KVCACHE_SPACE` to `0.5` and `VLLM_MAX_MODEL_LEN` to `1024` in `.env`, confirm swap is on (`free -h`), and `sudo systemctl restart vllm`. If the CPU lacks bf16 support and vLLM errors on dtype, set `VLLM_DTYPE=float32`.
- **"The model server is unavailable."** Check `systemctl status vllm` and that `VLLM_API_KEY` is the same for both services (they read the same `.env`).

## 7. Tests
```bash
/home/ubuntu/venv/bin/python -m pytest -q
```
`tests/test_app.py` runs the whole verification sequence with vLLM stubbed out, including a simulated restart (a new app instance on the same database file).

## 8. AI use disclosure
I used AI tools a lot in this project, as the assignment allows. I started with Google Gemini to build the first version and set up the EC2 server. When I had many errors, I moved to Anthropic's Claude. Claude wrote most of the code (login, admin, database, saved reports), the deployment scripts, the tests, and most of this README. Commits made with Claude show "Co-Authored-By: Claude".

My part: I chose the problem from my own experience, ran all the deployment steps on AWS, sent the errors back, and approved the fixes. For example, I upgraded the server to m7i-flex.large when vLLM ran out of memory, and I changed to the 1.5B model after I saw the 0.5B model was making up facts. I also tested the app and ran the deployment checks.

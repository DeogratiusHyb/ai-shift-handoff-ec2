#!/usr/bin/env bash
# vLLM's x86 CPU backend needs triton-cpu ("vLLM on x86 CPUs requires Triton
# (triton-cpu)"). The vllm-cpu wheel can pull in the regular (GPU) triton
# package instead. This replaces it with the matching triton-cpu wheel from
# the triton-lang/triton-cpu GitHub releases (the same source vLLM's
# requirements/cpu.txt uses).
set -euo pipefail
VENV="${VENV:-/home/ubuntu/venv}"
TAG="${TRITON_CPU_TAG:-v3.8.0}"

URL="$("$VENV/bin/python" - "$TAG" <<'PY'
import json, sys, urllib.request
tag = sys.argv[1]
def get(url):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json"})
    return json.load(urllib.request.urlopen(req, timeout=30))
try:
    rel = get(f"https://api.github.com/repos/triton-lang/triton-cpu/releases/tags/{tag}")
except Exception:
    rel = get("https://api.github.com/repos/triton-lang/triton-cpu/releases/latest")
py = f"cp{sys.version_info.major}{sys.version_info.minor}"
wheels = [a["browser_download_url"] for a in rel.get("assets", [])
          if a["name"].endswith(".whl") and "x86_64" in a["name"] and "linux" in a["name"]]
pick = [u for u in wheels if f"-{py}-" in u] or [u for u in wheels if "abi3" in u]
if not pick:
    sys.exit(f"No Linux x86_64 wheel for {py} in release {rel.get('tag_name')}: {wheels}")
print(pick[0])
PY
)"

echo "Installing triton-cpu from: $URL"
"$VENV/bin/pip" uninstall -y triton triton-cpu >/dev/null 2>&1 || true
"$VENV/bin/pip" install --no-deps "$URL"
"$VENV/bin/python" -c "from vllm.triton_utils import HAS_TRITON; print('HAS_TRITON =', HAS_TRITON)"

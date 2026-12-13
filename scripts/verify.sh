#!/usr/bin/env bash
# Runs the assignment's deployment checks against the live app and prints
# PASS/FAIL for each. Run it ON the EC2 host (it restarts the app service):
#
#   cd /home/ubuntu/handoff-app && bash scripts/verify.sh | tee verify-results.txt
#
# It asks for the admin's username/password (typed, never stored), creates a
# throwaway regular user, and deletes that user at the end.
set -uo pipefail

BASE="${BASE_URL:-http://127.0.0.1:8000}"
TEST_USER="${TEST_USER:-verify_user_$RANDOM}"
TEST_PASS="verify-pass-$RANDOM$RANDOM"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
ADMIN_JAR="$TMP/admin.txt"; USER_JAR="$TMP/user.txt"
FAILS=0

read -rp "Admin username: " ADMIN_USER
read -rsp "Admin password: " ADMIN_PASS; echo

json() { python3 -c "import json,sys; print(json.dumps(dict(zip(sys.argv[1::2], sys.argv[2::2]))))" "$@"; }
field() { python3 -c "import json,sys; print(json.load(sys.stdin).get('$1',''))"; }
# req JAR METHOD PATH [BODY] -> prints HTTP status; body saved to $TMP/body
req() {
  local jar="$1" method="$2" path="$3" body="${4:-}"
  if [ -n "$body" ]; then
    curl -s -o "$TMP/body" -w '%{http_code}' -b "$jar" -c "$jar" -X "$method" -H 'Content-Type: application/json' -d "$body" "$BASE$path"
  else
    curl -s -o "$TMP/body" -w '%{http_code}' -b "$jar" -c "$jar" -X "$method" "$BASE$path"
  fi
}
check() { # check "description" expected actual
  if [ "$2" = "$3" ]; then echo "PASS  $1 ($3)"; else echo "FAIL  $1 (expected $2, got $3: $(head -c 200 "$TMP/body"))"; FAILS=$((FAILS+1)); fi
}

echo "== Deployment checks against $BASE on $(date -u '+%Y-%m-%d %H:%M UTC') =="

check "Admin signs in" 200 "$(req "$ADMIN_JAR" POST /api/login "$(json username "$ADMIN_USER" password "$ADMIN_PASS")")"
check "Admin creates regular user '$TEST_USER'" 201 "$(req "$ADMIN_JAR" POST /api/admin/users "$(json username "$TEST_USER" password "$TEST_PASS")")"
USER_ID="$(field id < "$TMP/body")"

check "Regular user signs in (separate session)" 200 "$(req "$USER_JAR" POST /api/login "$(json username "$TEST_USER" password "$TEST_PASS")")"

NOTES="Closed register 2 at 5:50, drawer was \$12 short, recounted twice. Restocked cigarettes and coffee cups. Pump 4 card reader keeps declining cards, called Gulf service line, ticket 88412, tech coming tomorrow. Ice machine leaking a little. Need to order more 20oz lids."
echo "...  Generating a report through vLLM (CPU inference can take 30-120 s)"
T0=$(date +%s.%N)
STATUS="$(req "$USER_JAR" POST /api/handoff "$(json shift_name 'Overnight Cashier (8 PM - 6 AM)' raw_notes "$NOTES")")"
T1=$(date +%s.%N)
check "Regular user generates a handoff report" 200 "$STATUS"
cp "$TMP/body" "$TMP/gen.json"
MODEL="$(field model < "$TMP/gen.json")"; ELAPSED="$(field elapsed_ms < "$TMP/gen.json")"
echo "      model=$MODEL  app->vLLM elapsed_ms=$ELAPSED  browser-side round trip=$(python3 -c "print(round($T1-$T0,2))") s"

SAVE_BODY="$(python3 -c "
import json; g=json.load(open('$TMP/gen.json'))
print(json.dumps({'shift_name':'Overnight Cashier (8 PM - 6 AM)','raw_notes':'''$NOTES''','summary':g.get('summary','(none)'),'model':g.get('model',''),'elapsed_ms':g.get('elapsed_ms')}))")"
check "Regular user saves the report" 201 "$(req "$USER_JAR" POST /api/reports "$SAVE_BODY")"
REPORT_ID="$(field id < "$TMP/body")"

check "Regular user logs out" 200 "$(req "$USER_JAR" POST /api/logout)"
check "After logout, new input requires login" 401 "$(req "$USER_JAR" POST /api/handoff "$(json shift_name x raw_notes y)")"

RESTART_CMD="${RESTART_CMD:-sudo systemctl restart handoff-app}"
echo "...  Restarting the application ($RESTART_CMD)"
eval "$RESTART_CMD"
sleep 2
for _ in $(seq 1 30); do curl -s "$BASE/healthz" >/dev/null && break; sleep 1; done
check "App is back up after restart" 200 "$(req "$TMP/none.txt" GET /healthz)"

check "Regular user signs in again" 200 "$(req "$USER_JAR" POST /api/login "$(json username "$TEST_USER" password "$TEST_PASS")")"
check "Regular user retrieves saved report #$REPORT_ID after restart" 200 "$(req "$USER_JAR" GET "/api/reports/$REPORT_ID")"

check "Regular user is DENIED creating an account" 403 "$(req "$USER_JAR" POST /api/admin/users "$(json username "sneaky_$RANDOM" password sneakypass123)")"
req "$ADMIN_JAR" GET /api/admin/users >/dev/null
COUNT_SNEAKY="$(python3 -c "import json; print(sum(u['username'].startswith('sneaky_') for u in json.load(open('$TMP/body'))))")"
check "No account was created by that request" 0 "$COUNT_SNEAKY"

check "Admin deletes the regular user" 200 "$(req "$ADMIN_JAR" DELETE "/api/admin/users/$USER_ID")"
check "Deleted user's existing session can no longer retrieve the report" 401 "$(req "$USER_JAR" GET "/api/reports/$REPORT_ID")"
check "Fresh login with deleted credentials fails" 401 "$(req "$TMP/fresh.txt" POST /api/login "$(json username "$TEST_USER" password "$TEST_PASS")")"

echo
echo "== Request trace (app log line for the vLLM call) =="
${TRACE_CMD:-sudo journalctl -u handoff-app --since "15 min ago" --no-pager} 2>/dev/null | grep "vLLM trace" | tail -1
echo
if [ "$FAILS" -eq 0 ]; then echo "ALL CHECKS PASSED"; else echo "$FAILS CHECK(S) FAILED"; exit 1; fi

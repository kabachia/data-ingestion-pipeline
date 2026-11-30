#!/usr/bin/env bash
# Smoke test for a running stack: the dashboard is up, has data, and enforces roles.
# Used by CI after `docker compose up`, and after a release or a rollback.
#
#   scripts/smoke_test.sh [base-url]      # default http://localhost:8050
#
# Passwords come from DASHBOARD_FINANCE_PASSWORD / DASHBOARD_ADMISSIONS_PASSWORD, or .env.
set -euo pipefail

BASE="${1:-http://localhost:8050}"
if [[ -f .env ]]; then  # fill in from .env only what the environment does not set
  while IFS='=' read -r name value; do
    [[ -z "${!name:-}" ]] && export "$name=$value"
  done < <(grep '^DASHBOARD_[A-Z]*_PASSWORD=' .env)
fi
JAR="$(mktemp)"; trap 'rm -f "$JAR"' EXIT

fail() { echo "FAIL: $*" >&2; exit 1; }

page() {  # page <path>: render a dashboard page as the signed-in user
  curl -sf -b "$JAR" -H 'Content-Type: application/json' \
    "$BASE/dashboard/_dash-update-component" \
    -d '{"output":"page.children","outputs":{"id":"page","property":"children"},
         "inputs":[{"id":"url","property":"pathname","value":"'"$1"'"},
                   {"id":"dates","property":"start_date","value":null},
                   {"id":"dates","property":"end_date","value":null},
                   {"id":"intakes","property":"value","value":[]},
                   {"id":"programs","property":"value","value":[]},
                   {"id":"theme","property":"data","value":"light"}],
         "changedPropIds":["url.pathname"],"state":[]}'
}

sign_in() {  # sign_in <user> <password>
  rm -f "$JAR"
  [[ "$(curl -s -c "$JAR" -o /dev/null -w '%{http_code}' \
        --data-urlencode "username=$1" --data-urlencode "password=$2" "$BASE/login")" == 302 ]] \
    || fail "$1 cannot sign in"
}

curl -sf "$BASE/healthz" | grep -q '"ok"' || fail "healthz"
echo "ok   healthz"

[[ "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/dashboard/")" == 302 ]] \
  || fail "dashboard served without signing in"
echo "ok   sign-in required"

sign_in finance "${DASHBOARD_FINANCE_PASSWORD:?not set}"
page /dashboard/ | grep -q '"Paying students"' || fail "funnel page"
page /dashboard/ | grep -q 'No data for these filters' && fail "funnel page has no data"
page /dashboard/revenue | grep -q '"Expected fees"' || fail "revenue page for finance"
echo "ok   finance sees the funnel (with data) and revenue"

sign_in admissions "${DASHBOARD_ADMISSIONS_PASSWORD:?not set}"
page /dashboard/revenue | grep -q 'Not available for your role' \
  || fail "admissions can see revenue"
echo "ok   admissions is refused revenue"
echo "smoke test passed: $BASE"

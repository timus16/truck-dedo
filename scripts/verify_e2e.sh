#!/usr/bin/env bash
# =============================================================================
# Truck Dede - end-to-end verification of a running stack.
#
# Checks (in order):
#   1. GET /health on whatsapp-gateway, image-service, mcp-server, llm-service,
#      rag-service (HTTP 200 expected).
#   2. Gateway webhook handshake:
#      GET /webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=$WHATSAPP_VERIFY_TOKEN&hub.challenge=test123
#      -> response body must be exactly "test123".
#   3. Optional: POST /select_image {"count":1} on image-service (HTTP 200/404
#      both count as "service alive and routing"; only connection/5xx errors fail).
#
# Base URLs: defaults to localhost ports. Override per service with
# BASE_URLS="name=url name=url ..." (names: whatsapp-gateway image-service
# mcp-server llm-service rag-service), e.g.:
#   BASE_URLS="whatsapp-gateway=https://truck-dede-whatsapp-gateway.onrender.com" \
#     bash scripts/verify_e2e.sh
#
# WHATSAPP_VERIFY_TOKEN must match the gateway's configured token (read from
# .env if present); with an empty token the handshake check is skipped unless
# you export one.
#
# Prints a PASS/FAIL table and exits 1 if any check failed.
#
# NOTE (Windows): run via git-bash / WSL - `chmod +x` is not available on
# Windows, so invoke explicitly with `bash scripts/verify_e2e.sh`.
# =============================================================================
set -u

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ -f "$REPO_ROOT/.env" ]; then
  # shellcheck disable=SC1091
  set -a; . "$REPO_ROOT/.env"; set +a
fi

# --- base URLs (defaults; override via BASE_URLS="name=url ..." pairs) -------
GW_URL="http://localhost:8003"
IMG_URL="http://localhost:8001"
MCP_URL="http://localhost:8002"
LLM_URL="http://localhost:8000"
RAG_URL="http://localhost:8004"

# shellcheck disable=SC2206
_parts=${BASE_URLS:-}
for _pair in $_parts; do
  case "$_pair" in
    whatsapp-gateway=*) GW_URL="${_pair#*=}" ;;
    image-service=*)    IMG_URL="${_pair#*=}" ;;
    mcp-server=*)       MCP_URL="${_pair#*=}" ;;
    llm-service=*)      LLM_URL="${_pair#*=}" ;;
    rag-service=*)      RAG_URL="${_pair#*=}" ;;
  esac
done

FAILURES=0
RESULTS=()

check() {
  # check <label> <command...> ; command must exit 0
  local label="$1"; shift
  if "$@" >/dev/null 2>&1; then
    RESULTS+=("PASS  $label")
  else
    RESULTS+=("FAIL  $label")
    FAILURES=$((FAILURES + 1))
  fi
}

check_health() {
  # check_health <label> <base-url>
  local label="$1" base="$2"
  if [ -z "$base" ]; then
    RESULTS+=("FAIL  $label /health (no base URL)")
    FAILURES=$((FAILURES + 1))
    return
  fi
  check "$label /health" curl -fsS -o /dev/null --max-time 15 "$base/health"
}

echo "Truck Dede e2e verification"
echo "=========================="

# --- 1. health endpoints ------------------------------------------------------
check_health "whatsapp-gateway" "$GW_URL"
check_health "image-service"    "$IMG_URL"
check_health "mcp-server"       "$MCP_URL"
check_health "llm-service"      "$LLM_URL"
check_health "rag-service"      "$RAG_URL"

# --- 2. webhook handshake -----------------------------------------------------
if [ -n "${WHATSAPP_VERIFY_TOKEN:-}" ]; then
  body="$(curl -fsS --max-time 15 \
    "$GW_URL/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=${WHATSAPP_VERIFY_TOKEN}&hub.challenge=test123" 2>/dev/null || true)"
  if [ "$body" = "test123" ]; then
    RESULTS+=("PASS  gateway webhook handshake (echoed test123)")
  else
    RESULTS+=("FAIL  gateway webhook handshake (expected 'test123', got '${body:-<empty>}')")
    FAILURES=$((FAILURES + 1))
  fi
else
  RESULTS+=("SKIP  gateway webhook handshake (WHATSAPP_VERIFY_TOKEN not set)")
fi

# --- 3. optional /select_image probe -------------------------------------------
probe_status="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 \
  -X POST "$IMG_URL/select_image" \
  -H 'Content-Type: application/json' \
  -d '{"count":1}' 2>/dev/null)"
[ -n "$probe_status" ] || probe_status="000"
case "$probe_status" in
  2??|404)
    RESULTS+=("PASS  image-service /select_image probe (HTTP $probe_status)") ;;
  000)
    RESULTS+=("FAIL  image-service /select_image probe (unreachable)")
    FAILURES=$((FAILURES + 1)) ;;
  *)
    RESULTS+=("FAIL  image-service /select_image probe (HTTP $probe_status)")
    FAILURES=$((FAILURES + 1)) ;;
esac

# --- report ---------------------------------------------------------------------
echo ""
printf '%s\n' "${RESULTS[@]}"
echo ""
if [ "$FAILURES" -gt 0 ]; then
  echo "RESULT: FAIL ($FAILURES check(s) failed)"
  exit 1
fi
echo "RESULT: PASS (all checks passed)"
exit 0

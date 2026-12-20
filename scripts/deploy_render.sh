#!/usr/bin/env bash
# =============================================================================
# Truck Dede - trigger Render deploy hooks.
#
# Reads hook URLs from the environment (or .env in the repo root if present):
#   * RENDER_DEPLOY_HOOK_URL              - single hook, redeploys the blueprint
#   * RENDER_DEPLOY_HOOK_<SERVICE>        - per-service hooks, e.g.
#         RENDER_DEPLOY_HOOK_WHATSAPP_GATEWAY
#         RENDER_DEPLOY_HOOK_RASA
#         RENDER_DEPLOY_HOOK_IMAGE_SERVICE
#         RENDER_DEPLOY_HOOK_MCP_SERVER
#         RENDER_DEPLOY_HOOK_LLM_SERVICE
#         RENDER_DEPLOY_HOOK_RAG_SERVICE
#
# Usage:
#   bash scripts/deploy_render.sh            # from the repo root
#   RENDER_DEPLOY_HOOK_URL=... bash scripts/deploy_render.sh
#
# Fires each hook with `curl -fsS -X POST`, prints a result line per hook and
# exits non-zero if ANY hook fails. Render deploy hooks return 201/200 with a
# small JSON body; anything non-2xx makes curl -f fail.
#
# NOTE (Windows): run via git-bash / WSL - `chmod +x` is not available on
# Windows, so invoke explicitly with `bash scripts/deploy_render.sh`.
# =============================================================================
set -u

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ -f "$REPO_ROOT/.env" ]; then
  # shellcheck disable=SC1091
  set -a; . "$REPO_ROOT/.env"; set +a
  echo "Loaded environment from $REPO_ROOT/.env"
fi

FAILED=0
TRIGGERED=0

fire_hook() {
  local label="$1" url="$2"
  TRIGGERED=$((TRIGGERED + 1))
  if [ -z "$url" ]; then
    echo "SKIP  $label (no hook URL set)"
    return
  fi
  echo -n "POST  $label ... "
  if curl -fsS -X POST "$url"; then
    echo ""
    echo "OK    $label deploy triggered"
  else
    echo ""
    echo "FAIL  $label deploy hook returned an error"
    FAILED=$((FAILED + 1))
  fi
}

# Single blueprint-wide hook.
if [ -n "${RENDER_DEPLOY_HOOK_URL:-}" ]; then
  fire_hook "blueprint" "$RENDER_DEPLOY_HOOK_URL"
fi

# Per-service hooks: any RENDER_DEPLOY_HOOK_<SERVICE> variable in the env.
while IFS='=' read -r name url; do
  [ -n "$name" ] || continue
  fire_hook "$name" "$url"
done < <(env | grep '^RENDER_DEPLOY_HOOK_' | grep -v '^RENDER_DEPLOY_HOOK_URL=' || true)

if [ "$TRIGGERED" -eq 0 ]; then
  echo "No hooks configured. Set RENDER_DEPLOY_HOOK_URL or RENDER_DEPLOY_HOOK_<SERVICE>"
  echo "variables (Render dashboard -> service -> Settings -> Deploy Hook), or put them"
  echo "in $REPO_ROOT/.env"
  exit 1
fi

echo ""
if [ "$FAILED" -gt 0 ]; then
  echo "$FAILED of $TRIGGERED hook(s) FAILED"
  exit 1
fi
echo "All $TRIGGERED hook(s) triggered successfully"
exit 0

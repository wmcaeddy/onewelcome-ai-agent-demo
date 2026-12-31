#!/bin/bash
# Run once. You type the admin email and password. They are not saved in a file.
set -eu
cd "$(dirname "$0")"
C="docker compose --env-file ../.env -p open-webui"
read -rp "Admin email: " WEBUI_ADMIN_EMAIL
read -rsp "New password (12 or more characters, hidden): " WEBUI_ADMIN_PASSWORD; echo
read -rsp "Same password again: " AGAIN; echo
[ "$WEBUI_ADMIN_PASSWORD" = "$AGAIN" ] || { echo "Not the same. Run it again."; exit 1; }
[ ${#AGAIN} -ge 12 ] || { echo "Too short. Run it again."; exit 1; }
export WEBUI_ADMIN_EMAIL WEBUI_ADMIN_PASSWORD
$C up -d --force-recreate
ready() {
  for i in $(seq 90); do curl -sf -m 3 localhost:3200/health >/dev/null && return; sleep 2; done
  echo "Did not start"; $C stop; exit 1
}
ready
if curl -s localhost:3200/api/config | grep -q '"onboarding": *true'; then
  $C stop; echo "No admin was made. Stopped again."; exit 1
fi
# Start again without the password in the container settings.
unset WEBUI_ADMIN_EMAIL WEBUI_ADMIN_PASSWORD AGAIN
$C up -d --force-recreate
ready
echo "ADMIN READY"

#!/bin/bash
# Tests the same rules with a throwaway key. Uses port 3999, then removes itself.
set -eu
cd "$(dirname "$0")"
export HOST=test.invalid PORT=3999 CONF=test/gateway.yaml
export ISSUER=http://idp:8080 JWKS=http://idp:8080/jwks.json
sed "s|@HOST@|$HOST|;s|@ISSUER@|$ISSUER|;s|@JWKS@|$JWKS|" gateway.tmpl.yaml > $CONF
export SESSION_KEY=$(openssl rand -hex 32)
export AGENT_KEY=$(openssl rand -hex 32) BANK_NET=agent-gw-test-link
C="docker compose -p agent-gw-test"
trap 'docker rm -f agent-gw-idp agent-gw-harbour >/dev/null 2>&1; $C down -t 1 >/dev/null 2>&1; docker network rm $BANK_NET >/dev/null 2>&1' EXIT
docker network create $BANK_NET >/dev/null
# A separate throwaway copy of the bank, so the live test data is not touched.
docker run -d --name agent-gw-harbour --network $BANK_NET --network-alias harbour -e AGENT_KEY -e LINKS=user1=maya -e STATE_FILE=/tmp/s.json \
  -v "$(cd .. && pwd)/test-bank/app.py":/app.py:ro python:3.12-slim python /app.py >/dev/null
$C build -q bank
$C create >/dev/null 2>&1
docker run -d --name agent-gw-idp --network agent-gw-test_default --network-alias idp \
  -v ./test/t.py:/t.py:ro agent-gw-test-bank python /t.py idp >/dev/null
sleep 3
$C up -d >/dev/null 2>&1
sleep 6
docker exec agent-gw-idp python /t.py run

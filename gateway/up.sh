#!/bin/bash
# Usage: ./up.sh public-host-name     (for example agentgw.example.com)
set -eu
cd "$(dirname "$0")"
set -a; . ../.env; set +a
export HOST=$1 PORT=3000 CONF=gateway.yaml
sed "s|@HOST@|$HOST|;s|@ISSUER@|$ISSUER|;s|@JWKS@|$JWKS|" gateway.tmpl.yaml > $CONF
[ -f .key ] || (umask 077; openssl rand -hex 32 > .key)
export SESSION_KEY=$(cat .key)
docker compose -p agent-gw up -d --build --force-recreate

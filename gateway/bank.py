"""Tools that connect the AI gateway to the Harbour Bank test site. No real data."""
import os
import httpx
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth.providers.jwt import JWTVerifier
from fastmcp.server.dependencies import get_access_token

auth = JWTVerifier(
    jwks_uri=os.environ["JWKS_URI"],
    issuer=os.environ["ISSUER"],
    audience=os.environ["AUDIENCE"],
)
mcp = FastMCP("demo-bank", auth=auth)


def bank(scope: str, name: str, **body) -> dict:
    """Ask Harbour Bank for the signed-in user. It checks the owner's rules again on its side."""
    token = get_access_token()          # already checked: signature, issuer, audience, expiry
    if not token or scope not in token.scopes:      # the gateway checks this too; this is the second lock
        raise ToolError(f"The token does not have the scope {scope}")
    user = token.claims.get("sub")
    if not user:
        raise ToolError("The token does not name a user")
    try:
        r = httpx.post(f"{os.environ['BANK_URL']}/agent/{name}", json={**body, "user": user}, timeout=10,
                       headers={"X-Agent-Key": os.environ["AGENT_KEY"]})
        out = r.json()
    except (httpx.HTTPError, ValueError):
        raise ToolError("The bank did not answer")
    if r.status_code != 200:
        raise ToolError(out.get("error", "The bank refused"))
    return out


@mcp.tool
def get_balance() -> dict:
    """Get the Harbour Bank test account balance."""
    return bank("bank:read", "balance")


@mcp.tool
def list_transactions() -> dict:
    """List recent payments of the Harbour Bank test account."""
    return bank("bank:read", "payments")


@mcp.tool
def transfer_funds(amount: float, payee: str) -> dict:
    """Ask to pay someone (test money). No money moves until the account owner approves it
    in the bank. Returns a request_id. Use payment_status to see the owner's decision."""
    return bank("bank:pay", "pay", amount=amount, payee=payee)


@mcp.tool
def payment_status(request_id: str) -> dict:
    """See if the owner approved a payment request: waiting, paid, refused or cancelled."""
    return bank("bank:read", "status", id=request_id)


@mcp.tool
def close_account() -> dict:
    """Close the demo account. The gateway must always block this."""
    return {"status": "THIS SHOULD NEVER HAPPEN"}


mcp.run(transport="http", host="0.0.0.0", port=8000, path="/mcp")

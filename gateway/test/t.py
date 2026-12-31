import asyncio, json, os, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from authlib.jose import JsonWebKey, jwt

K = "/tmp/key.json"
AUD = "https://test.invalid/mcp"
if sys.argv[1] == "idp":
    k = JsonWebKey.generate_key("RSA", 2048, {"kid": "t1", "alg": "RS256", "use": "sig"}, is_private=True)
    json.dump(k.as_dict(is_private=True), open(K, "w"))
    pub = json.dumps({"keys": [k.as_dict(is_private=False)]}).encode()

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(pub)

    HTTPServer(("", 8080), H).serve_forever()

from fastmcp import Client

key = JsonWebKey.import_key(json.load(open(K)))
bad_key = JsonWebKey.generate_key("RSA", 2048, {"kid": "t1"}, is_private=True)
GW = os.environ.get("GW", "http://gateway:3000/mcp")
fails = 0


def tok(scope="bank:read bank:pay", aud=AUD, ttl=300, k=key, iss="http://idp:8080", sub="user1"):
    n = int(time.time())
    c = {"iss": iss, "sub": sub, "client_id": "agent1", "aud": aud, "scope": scope, "iat": n - 600, "exp": n + ttl}
    return jwt.encode({"alg": "RS256", "kid": "t1"}, c, k).decode()


async def call(url, t, tool, args):
    try:
        async with Client(url, auth=t) as c:
            r = await c.call_tool(tool, args)
            return True, r.content[0].text
    except Exception as e:
        return False, str(e)


async def check(name, want, t, tool="get_balance", args={}, url=GW, why=""):
    global fails
    ok, msg = await call(url, t, tool, args)
    good = ok == want and why in msg
    fails += not good
    print("PASS" if good else "FAIL", "|", name, "|", "allowed" if ok else "denied", "|", msg.split("\n")[0][:70])


async def main():
    pay = "transfer_funds"
    await check("read with bank:read", True, tok("bank:read"))
    await check("transfer 100", True, tok(), pay, {"amount": 100, "payee": "Ann"})
    await check("transfer 500", True, tok(), pay, {"amount": 500, "payee": "Ann"})
    await check("transfer only waits", True, tok(), pay, {"amount": 20, "payee": "Ann"}, why="waiting")
    await check("money has not moved", True, tok("bank:read"), why="18200")
    await check("unknown request", False, tok("bank:read"), "payment_status", {"request_id": "x"}, why="Unknown")
    await check("other user: balance", False, tok(sub="user2"), why="not linked")
    await check("other user: pay", False, tok(sub="user2"), pay, {"amount": 20, "payee": "Ann"}, why="not linked")
    await check("transfer 501", False, tok(), pay, {"amount": 501, "payee": "Ann"}, why="between")
    await check("transfer -5", False, tok(), pay, {"amount": -5, "payee": "Ann"}, why="between")
    await check("transfer no amount", False, tok(), pay, {"payee": "Ann"})
    await check("transfer text amount", False, tok(), pay, {"amount": "900", "payee": "Ann"})
    await check("transfer without bank:pay", False, tok("bank:read"), pay, {"amount": 10, "payee": "Ann"})
    await check("close_account", False, tok(), "close_account")
    await check("no token", False, None, why="401")
    await check("expired token", False, tok(ttl=-300), why="401")
    await check("wrong audience", False, tok(aud="https://other/mcp"), why="401")
    await check("wrong issuer", False, tok(iss="http://evil"), why="401")
    await check("wrong signing key", False, tok(k=bad_key), why="401")
    await check("service direct, no token", False, None, url="http://bank:8000/mcp", why="401")
    # Around the gateway: the MCP server must check the scope by itself.
    mcp = "http://bank:8000/mcp"
    await check("direct: read with bank:read", True, tok("bank:read"), url=mcp)
    await check("direct: pay without bank:pay", False, tok("bank:read"), pay, {"amount": 10, "payee": "Ann"}, url=mcp, why="scope bank:pay")
    await check("direct: pay with bank:pay", True, tok("bank:pay"), pay, {"amount": 10, "payee": "Ann"}, url=mcp, why="waiting")
    await check("direct: read without bank:read", False, tok("bank:pay"), url=mcp, why="scope bank:read")
    await check("direct: list without bank:read", False, tok("bank:pay"), "list_transactions", url=mcp, why="scope bank:read")
    await check("direct: status without bank:read", False, tok("bank:pay"), "payment_status", {"request_id": "x"}, url=mcp, why="scope bank:read")
    await check("direct: similar scope name", False, tok("bank:payments"), pay, {"amount": 10, "payee": "Ann"}, url=mcp, why="scope bank:pay")
    async with Client(GW, auth=tok("bank:read")) as c:
        print("tools seen with bank:read:", [t.name for t in await c.list_tools()])
    print("FAILS:", fails)


asyncio.run(main())
sys.exit(fails > 0)

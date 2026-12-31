"""Usage: python3 test.py   Starts the bank on a spare port and tests every rule."""
import base64, hashlib, http.client, json, os, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, parse_qsl, urlsplit

PORT = "3987"
URL = "http://127.0.0.1:" + PORT
here = os.path.dirname(os.path.abspath(__file__))
fails = 0


def call(path, body=None, cookie="", kind="application/json", **more):
    req = urllib.request.Request(URL + path, None if body is None else json.dumps(body).encode(),
                                 {"Content-Type": kind, "Cookie": cookie, **{k.replace("_", "-"): v for k, v in more.items()}})
    try:
        r = urllib.request.urlopen(req, timeout=5)
    except urllib.error.HTTPError as e:
        r = e
    return r.status, json.loads(r.read()), r.headers.get("Set-Cookie", "").split(";")[0]


def check(name, got, want):
    global fails
    fails += got != want
    print("ok  " if got == want else "FAIL", name, "" if got == want else f"got {got}, want {want}")


def do(who, name, **b):
    s, j, _ = call("/api/do/" + name, b, C[who])
    return s, j.get("result", "Denied")


def me(who):
    return call("/api/me", cookie=C[who])[1]


with tempfile.TemporaryDirectory() as d:
    p = subprocess.Popen([sys.executable, here + "/app.py"],
                         env={**os.environ, "STATE_FILE": d + "/s.json", "PORT": PORT, "BIND": "127.0.0.1", "COOLDOWN": "2", "AGENT_KEY": "k1",
                              "LINKS": "u-maya=maya,u-daniel=daniel,u-iris=iris"})
    try:
        for _ in range(50):
            try:
                call("/health"); break
            except OSError:
                time.sleep(.1)
        C = {u: call("/api/login", {"user": u})[2] for u in ("maya", "daniel", "omar", "nina", "iris", "grace", "tomas")}
        check("no sign-in is refused", call("/api/do/transfer", {"amount": 1, "payee": "City Power"})[0], 401)
        check("unknown person is refused", call("/api/login", {"user": "x"})[0], 400)
        check("form post from another site is refused", call("/api/do/reset", {}, C["maya"], "text/plain")[0], 400)
        check("small transfer to known payee", do("maya", "transfer", amount=200, payee="City Power"), (200, "Allowed"))
        check("balance went down", me("maya")["balance"], 18000.0)
        check("exactly 5000 is allowed", do("maya", "transfer", amount=5000, payee="City Power"), (200, "Allowed"))
        for bad in (0, -5, "5", True, None, 1e999, 0.001):
            check(f"amount {bad!r} is refused", do("maya", "transfer", amount=bad, payee="City Power")[0], 400)
        check("more than the balance is refused", do("maya", "transfer", amount=90000, payee="City Power")[0], 400)
        check("above 5000 waits", do("maya", "transfer", amount=5000.01, payee="City Power"), (200, "Waiting"))
        check("new payee waits", do("maya", "transfer", amount=10, payee="<b>New</b>"), (200, "Waiting"))
        check("money has not moved yet", me("maya")["balance"], 13000.0)
        a, b = [x["id"] for x in me("daniel")["pending"]]
        check("owner cannot approve own transfer", do("maya", "cosign", id=a, ok=True)[0], 403)
        check("advisor cannot approve", do("omar", "cosign", id=a, ok=True)[0], 403)
        check("co-owner approves", do("daniel", "cosign", id=a, ok=True), (200, "Allowed"))
        check("cannot approve twice", do("daniel", "cosign", id=a, ok=True)[0], 404)
        check("co-owner refuses", do("daniel", "cosign", id=b, ok=False), (200, "Refused"))
        check("only the approved one was paid", me("maya")["balance"], 7999.99)
        check("advisor without access sees no balance", me("omar")["balance"], None)
        check("co-owner cannot add advisor", do("daniel", "delegate", advisor="omar", scopes=["balance"])[0], 403)
        check("cannot share transfer rights", do("maya", "delegate", advisor="omar", scopes=["transfer"])[0], 400)
        check("owner adds advisor", do("maya", "delegate", advisor="omar", scopes=["balance"])[0], 200)
        check("advisor is blocked during the wait", me("omar")["balance"], None)
        time.sleep(2.2)
        check("advisor sees balance after the wait", me("omar")["balance"], 7999.99)
        check("advisor does not see unshared payments", me("omar")["history"], None)
        check("advisor cannot transfer", do("omar", "transfer", amount=1, payee="City Power")[0], 403)
        check("advisor sees only own log lines", {x["who"] for x in me("omar")["log"]}, {"Omar Reyes"})
        check("owner stops advisor", do("maya", "undelegate", advisor="omar")[0], 200)
        check("advisor is blocked at once", me("omar")["balance"], None)
        check("app can read", do("maya", "try-app")[0], 200)
        do("maya", "app", on=False)
        check("app is blocked after stop", do("maya", "try-app")[0], 403)
        check("agent asks to pay", do("maya", "try-agent"), (200, "Waiting"))
        g = me("maya")["pending"][0]["id"]
        check("co-owner cannot use the wrong approval", do("daniel", "cosign", id=g, ok=True)[0], 404)
        check("co-owner cannot approve agent", do("daniel", "approve-agent", id=g, ok=True)[0], 403)
        check("owner approves agent", do("maya", "approve-agent", id=g, ok=True)[0], 200)
        check("history names agent and consent", me("maya")["history"][0]["how"], "Paid by AI agent, with consent from Maya Lin")
        do("maya", "try-agent"); do("maya", "agent", on=False)
        check("stopping the agent clears its requests", me("maya")["pending"], [])
        check("stopped agent is blocked", do("maya", "try-agent")[0], 403)
        do("maya", "device", risky=True)
        check("new device hides balance", me("maya")["balance"], None)
        check("new device hides log", me("maya")["log"], [])
        check("new device cannot transfer", do("maya", "transfer", amount=1, payee="City Power")[0], 401)
        check("wrong code is refused", do("maya", "stepup", code="1")[0], 400)
        check("right code works", do("maya", "stepup", code="000000")[0], 200)
        check("balance is back", me("maya")["balance"] is not None, True)
        check("advisor cannot reset", do("omar", "reset")[0], 403)
        check("owner resets", do("maya", "reset")[0], 200)
        check("reset restores balance", me("maya")["balance"], 18200.0)
        ag = lambda n, k="k1", h={}, user="u-maya", **b: call("/agent/" + n, {**b, "user": user}, X_Agent_Key=k, **h)[:2]
        check("agent door needs the key", [ag("balance", k)[0] for k in ("", "k2")], [404, 404])
        check("agent door is closed to the public address", ag("balance", h={"Cf_Ray": "x"})[0], 404)
        check("agent reads balance", ag("balance")[1]["balance"], 18200.0)
        s1, a1 = ag("pay", payee="Ann", amount=50)
        check("agent request waits", (s1, a1["status"], me("maya")["balance"]), (200, "waiting", 18200.0))
        for u in ("u-other", "", None, ["u-maya"], "maya", "u-daniel", "u-iris"):
            check(f"agent of user {u!r} gets nothing", [ag(n, user=u, payee="A", amount=1)[0] for n in ("balance", "payments", "pay")], [403] * 3)
            check(f"agent of user {u!r} cannot see Maya's request", ag("status", user=u, id=a1["request_id"])[0], 404)
        check("request names the person", me("maya")["pending"][0]["for_id"], "maya")
        check("agent cannot approve", ag("approve-agent", id=a1["request_id"], ok=True)[0], 404)
        check("Daniel cannot approve it", do("daniel", "approve-agent", id=a1["request_id"], ok=True)[0], 403)
        do("maya", "approve-agent", id=a1["request_id"], ok=True)
        check("agent sees paid", (ag("status", id=a1["request_id"])[1]["status"], me("maya")["balance"]), ("paid", 18150.0))
        a2 = ag("pay", payee="Ann", amount=5)[1]["request_id"]; do("maya", "approve-agent", id=a2, ok=False)
        a3 = ag("pay", payee="Ann", amount=5)[1]["request_id"]; do("maya", "agent", on=False)
        check("agent sees refused and cancelled", [ag("status", id=x)[1]["status"] for x in (a2, a3)], ["refused", "cancelled"])
        check("stopped agent gets nothing", [ag(n, payee="A", amount=1)[0] for n in ("balance", "payments", "pay")], [403] * 3)
        do("maya", "agent", on=True)
        check("bad agent amounts are refused", [ag("pay", payee="A", amount=x)[0] for x in (-1, "5", 99999)], [400] * 3)
        check("at most 10 requests wait", [ag("pay", payee="A", amount=1)[0] for _ in range(11)][-2:], [200, 429])
        check("no money moved", me("maya")["balance"], 18150.0)
        do("maya", "reset")
        # Two people, in both directions
        check("co-owner starts a large transfer", do("daniel", "transfer", amount=6000, payee="City Power"), (200, "Waiting"))
        x = me("maya")["pending"][0]["id"]
        check("co-owner cannot approve own transfer", do("daniel", "cosign", id=x, ok=True)[0], 403)
        check("other account owner cannot approve", do("iris", "cosign", id=x, ok=True)[0], 403)
        check("policy manager cannot approve", do("grace", "cosign", id=x, ok=True)[0], 403)
        check("main owner approves it", do("maya", "cosign", id=x, ok=True), (200, "Allowed"))
        top = me("maya")["log"][0]
        check("log shows both signatures", (top["result"], top["request"]["resource"]["signed_by"]), ("ALLOW", ["daniel", "maya"]))
        # Someone else's account
        i = me("iris")
        check("other owner sees nothing", (i["balance"], i["history"], "pending" in i, "app" in i, i["payees"]), (None, None, False, False, []))
        check("other owner can do nothing", [do("iris", n, **b)[0] for n, b in (("transfer", dict(amount=1, payee="A")), ("delegate", dict(advisor="omar", scopes=["balance"])),
              ("app", dict(on=False)), ("reset", {}), ("try-agent", {}), ("policy", dict(limit=1, cooldown=1, new_payee_needs_two=True)))], [403] * 6)
        # Policy manager and live rules
        g = me("grace")
        check("policy manager sees no money", (g["balance"], g["history"], "pending" in g), (None, None, False))
        new = dict(limit=3000, cooldown=0, new_payee_needs_two=False)
        check("owners cannot change rules", [do(u, "policy", **new)[0] for u in ("maya", "daniel", "omar")], [403] * 3)
        for bad in ({"limit": -1}, {"limit": "5"}, {"limit": True}, {"cooldown": 90000}, {"new_payee_needs_two": 1}):
            check(f"bad rule {bad} is refused", do("grace", "policy", **{**new, **bad})[0], 400)
        check("4000 is paid under the old rule", do("maya", "transfer", amount=4000, payee="City Power"), (200, "Allowed"))
        check("policy manager changes rules", do("grace", "policy", **new)[0], 200)
        check("4000 waits under the new rule", do("maya", "transfer", amount=4000, payee="City Power"), (200, "Waiting"))
        check("new payee is paid under the new rule", do("maya", "transfer", amount=10, payee="Ann"), (200, "Allowed"))
        do("maya", "delegate", advisor="tomas", scopes=["balance"])
        check("no wait under the new rule", me("tomas")["balance"] is not None, True)
        # Budget app
        b = lambda u: call("/api/budget", cookie=C.get(u, ""))
        check("budget app shows payments to Maya", (b("maya")[0], bool(b("maya")[1]["payments"])), (200, True))
        check("budget app is closed to others", [b(u)[0] for u in ("daniel", "omar", "iris", "grace", "nobody")], [403] * 4 + [401])
        do("maya", "app", on=False); do("maya", "try-app")
        z = b("maya")[1]
        check("stopped budget app has no payments", (z["payments"], z["stream"][-1]["ok"]), (None, False))
        check("consent change is in the log", any(x["kind"] == "directory" for x in me("maya")["log"]), True)
        # Pages, step-up, claims
        check("advisor cannot open advisor page", do("omar", "open", page="Advisor access")[0], 403)
        check("unknown page", do("maya", "open", page="x")[0], 404)
        do("maya", "open", page="Overview")
        check("opening a page is logged", [x["action"] for x in me("maya")["log"][:3]], ["statements", "balance", "open-page"])
        do("daniel", "device", risky=True)
        d1 = me("daniel")
        check("new device asks for the extra check", (d1["stepup"], d1["claims"]["acr"], d1["log"], d1["stream"]), (True, "pwd", [], []))
        do("daniel", "stepup", code="000000")
        check("claims show the stronger sign-in", (me("daniel")["stepup"], me("daniel")["claims"]["acr"]), (False, "mfa"))
        check("claims name the other owner", me("maya")["claims"]["joint_owners"], ["daniel"])
        check("policy manager resets rules too", (do("grace", "reset")[0], me("maya")["policy"]["limit"]), (200, 5000))
        for page in ("/", "/budget", "/guide"):
            check("page " + page, urllib.request.urlopen(URL + page, timeout=5).status, 200)
        check("other files are not served", call("/app.py")[0], 404)
        call("/api/logout", {}, C["maya"])
        check("old session is dead after sign-out", do("maya", "try-app")[0], 401)
    finally:
        p.terminate()


# ---------- Sign-in with OneWelcome, against a small fake sign-in server ----------
IDP = "http://127.0.0.1:3986"
want, change = {}, {}       # the last authorization request, and changes to the next ID token


class Idp(BaseHTTPRequestHandler):
    def out(self, x):
        self.send_response(200); self.end_headers(); self.wfile.write(json.dumps(x).encode())

    def do_GET(self):
        self.out({"authorization_endpoint": IDP + "/authorize", "token_endpoint": IDP + "/token"})

    def do_POST(self):
        f = dict(parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        pkce = base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        if pkce != want["code_challenge"] or f["redirect_uri"] != want["redirect_uri"] or f["client_id"] != "bank":
            return self.out({"error": "invalid_grant"})
        c = {"iss": IDP, "aud": "bank", "sub": "u-maya", "exp": time.time() + 60, "nonce": want["nonce"], **change}
        self.out({"id_token": "x." + base64.urlsafe_b64encode(json.dumps(c).encode()).rstrip(b"=").decode() + ".x"})

    def log_message(self, *a):
        pass


def get(path, cookie=""):
    c = http.client.HTTPConnection("127.0.0.1", int(PORT), timeout=5)
    c.request("GET", path, headers={"Cookie": cookie})
    x = c.getresponse()
    return x.status, x.read().decode(), x.getheader("Location"), [v for k, v in x.getheaders() if k == "Set-Cookie"]


def signin(state=None, cookie=None, extra="", **c):
    """One sign-in. Returns status, page, session cookie and the callback address."""
    change.clear(); change.update(c)
    _, _, to, ck = get("/login/onewelcome")
    want.clear(); want.update({k: v[0] for k, v in parse_qs(urlsplit(to).query).items()})
    flow = ck[0].split(";")[0] if cookie is None else cookie
    back = "/callback?code=c1&state=" + (want["state"] if state is None else state) + extra
    s, page, _, ck = get(back, flow)
    return s, page, next((x.split(";")[0] for x in ck if x.startswith("sid=")), ""), (back, flow)


idp = HTTPServer(("127.0.0.1", 3986), Idp)
threading.Thread(target=idp.serve_forever, daemon=True).start()
with tempfile.TemporaryDirectory() as d:
    p = subprocess.Popen([sys.executable, here + "/app.py"], stdout=subprocess.DEVNULL,
                         env={**os.environ, "STATE_FILE": d + "/s.json", "PORT": PORT, "BIND": "127.0.0.1", "AGENT_KEY": "k1",
                              "LINKS": "u-maya=maya", "OIDC_ISSUER": IDP, "OIDC_CLIENT": "bank", "PUBLIC_URL": "https://bank.test"})
    try:
        for _ in range(50):
            try:
                call("/health"); break
            except OSError:
                time.sleep(.1)
        check("Maya cannot be chosen from the list", call("/api/login", {"user": "maya"})[0], 403)
        check("other test people still can", call("/api/login", {"user": "daniel"})[0], 200)
        s, page, sid, back = signin()
        check("sign-in works", (s, bool(sid)), (302, True))
        check("request uses code, PKCE and openid", (want["response_type"], want["code_challenge_method"], want["scope"], want["redirect_uri"]),
              ("code", "S256", "openid", "https://bank.test/callback"))
        C = {"maya": sid}
        check("the person is Maya, with the OneWelcome ID", (me("maya")["user"]["id"], me("maya")["claims"]["sub"], me("maya")["real"]), ("maya", "u-maya", True))
        check("the same callback works only once", get(*back)[0], 400)
        s, page, sid, _ = signin(sub="u-<b>x")
        check("unlinked user gets no session", (s, sid, "u-&lt;b&gt;x" in page), (403, "", True))
        for name, c in {"wrong nonce": {"nonce": "x"}, "wrong audience": {"aud": "other"}, "two audiences": {"aud": ["bank", "x"]}, "wrong issuer": {"iss": "http://evil"},
                        "expired": {"exp": 1}, "no user": {"sub": ""}}.items():
            check("ID token refused: " + name, signin(**c)[0::2][:2], (502, ""))
        check("wrong state is refused", signin(state="x")[0], 400)
        check("callback from another browser is refused", signin(cookie="flow=x")[0], 400)
        check("wrong issuer in the callback is refused", signin(extra="&iss=http://evil")[0], 400)
        check("user who says no gets no session", get("/callback?error=access_denied")[0], 400)
        ag = lambda n, user, **b: call("/agent/" + n, {**b, "user": user}, X_Agent_Key="k1")[:2]
        a = ag("pay", "u-maya", payee="City Power", amount=20)[1]["request_id"]
        check("same user approves", do("maya", "approve-agent", id=a, ok=True), (200, "Allowed"))
        check("agent of the same user sees it", (ag("status", "u-maya", id=a)[1]["status"], me("maya")["balance"]), ("paid", 18180.0))
        check("agent of another user is refused", ag("balance", "u-x")[0], 403)
    finally:
        p.terminate(); idp.shutdown()

# The rule itself: even a main owner cannot approve for another person.
sys.path.insert(0, here); sys.dont_write_bytecode = True
import app
q = app.question({"uid": "maya", "mfa": False, "risky": False}, "approve-agent", requested_for="iris")
check("owner cannot approve for another person", app.evaluate(q)[:2], ("DENY", "Same person"))
print("FAILED:" if fails else "All passed.", fails or "")
sys.exit(bool(fails))

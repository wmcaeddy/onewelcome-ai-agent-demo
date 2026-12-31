"""Harbour Bank: a small test bank. Fake people, fake money, no real data.
Every rule is checked here on the server, never only in the browser.
All rules live in evaluate(). The rest of the code only asks it and obeys."""
import base64, copy, hashlib, hmac, html, json, os, secrets, threading, time
import urllib.parse, urllib.request
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.environ.get("STATE_FILE", "/data/state.json")
COOLDOWN = int(os.environ.get("COOLDOWN", "120"))
ACCOUNT = "HB-20417"
AGENT_KEY = os.environ.get("AGENT_KEY", "")   # shared with the gateway tool only
# Sign-in with OneWelcome (OpenID Connect, public client with PKCE). Empty: only test people.
ISSUER = os.environ.get("OIDC_ISSUER", "")
CLIENT = os.environ.get("OIDC_CLIENT", "")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")
if CLIENT and not (ISSUER and PUBLIC_URL):
    raise SystemExit("OIDC_CLIENT also needs OIDC_ISSUER and PUBLIC_URL")
# Which OneWelcome user is which bank customer: "user-id=maya,other-id=daniel"
LINKS = {a.strip(): b.strip() for a, _, b in (x.rpartition("=") for x in os.environ.get("LINKS", "").split(",")) if a.strip()}
CODE = "000000"     # demo step-up code, shown on the page on purpose

USERS = {
    "maya": {"name": "Maya Lin", "role": "owner", "accounts": [ACCOUNT]},
    "daniel": {"name": "Daniel Lin", "role": "co-owner", "accounts": [ACCOUNT]},
    "iris": {"name": "Iris Vale", "role": "owner", "accounts": ["HB-30955"]},
    "omar": {"name": "Omar Reyes", "role": "advisor", "accounts": []},
    "nina": {"name": "Nina Park", "role": "advisor", "accounts": []},
    "tomas": {"name": "Tomas Berg", "role": "advisor", "accounts": []},
    "grace": {"name": "Grace Holt", "role": "policy manager", "accounts": []},
}
if not set(LINKS.values()) <= set(USERS):
    raise SystemExit("LINKS names an unknown bank customer")
# These people cannot be chosen from the list. They must sign in with OneWelcome.
REAL = {"maya", *LINKS.values()} if CLIENT else set()
SCOPES = {"balance", "statements"}
PAGES = {"owner": ["Overview", "Transfers", "Advisor access", "Security and apps"],
         "co-owner": ["Overview", "Transfers", "Security and apps"],
         "advisor": ["Overview", "Transfers"],
         "policy manager": ["Policy"]}
START = {
    "balance": 18200.0,
    "payees": ["City Power", "Water Board"],
    "history": [
        {"at": 1798452000, "text": "Green Market", "amount": -61.2, "how": "Card"},
        {"at": 1798365600, "text": "City Power", "amount": -84.5, "how": "Paid by Maya Lin"},
        {"at": 1798279200, "text": "Salary", "amount": 3200.0, "how": "Incoming"},
    ],
    "pending": [], "grants": {}, "app": True, "agent": True, "log": [], "asks": {}, "n": 0,
    # Rules that the policy manager can change while the bank runs.
    "policy": {"limit": 5000, "cooldown": COOLDOWN, "new_payee_needs_two": True, "version": 1},
}
lock = threading.RLock()
sessions = {}
flows = {}          # sign-ins that have started but not finished
stream = []         # last calls of the budget app


def load():
    try:
        with open(STATE) as f:
            return {**copy.deepcopy(START), **json.load(f)}
    except (OSError, ValueError):
        return copy.deepcopy(START)


db = load()


def save():
    with open(STATE + ".tmp", "w") as f:
        json.dump(db, f)
    os.replace(STATE + ".tmp", STATE)


class Deny(Exception):
    logged = False

    def __init__(self, text, status=403):
        super().__init__(text)
        self.status = status


def log(who, action, result, why, kind="decision", policy="", request=None, response=None):
    db["n"] += 1
    db["log"] = ([{"n": db["n"], "at": time.time(), "who": who, "action": action, "result": result, "why": why,
                   "kind": kind, "policy": policy, "request": request, "response": response}] + db["log"])[:120]


def grant_state(uid):
    g = db["grants"].get(uid)
    if not g:
        return None
    return "active" if time.time() >= g["from"] else "waiting"


def evaluate(q):
    """The policy: the only place with rules. Takes a question, returns (decision, rule, reason).
    A real policy server could replace this function."""
    sub, act_, res, ctx, rules = q["subject"], q["action"], q["resource"], q["context"], db["policy"]
    role = sub["role"]
    if role == "agent":        # the agent only has the rights of the person who signed in to it
        if not sub["on_behalf_of"]:
            return "DENY", "Same person", "This OneWelcome user is not linked to a bank customer"
        if USERS[sub["on_behalf_of"]]["role"] != "owner" or res["account"] not in USERS[sub["on_behalf_of"]]["accounts"]:
            return "DENY", "Same person", "The agent's user is not the main owner of this account"
    if role in ("app", "agent"):
        if not sub["consent"]:
            return "DENY", "Consent", "The owner stopped this access"
        if act_ in sub["scopes"]:
            return "ALLOW", "Consent", "The owner gave consent"
        if role == "agent" and act_ == "pay":
            return "NEEDS_CONSENT", "Agent payments", "Agent payments need your consent"
        return "DENY", "Consent", "The owner did not share this"
    if act_ == "open-page":
        ok = res["page"] in PAGES[role]
        return ("ALLOW" if ok else "DENY"), "Page access", ("This role may open the page" if ok else "Not for this role")
    if role == "policy manager":
        ok = act_ in ("change-policy", "read-log", "reset")
        return ("ALLOW" if ok else "DENY"), "Separate duties", ("Policy manager task" if ok else "Policy managers cannot use accounts")
    if act_ == "change-policy":
        return "DENY", "Separate duties", "Only the policy manager can do this"
    if role == "advisor":
        g = sub["delegation"]
        if act_ not in SCOPES:
            return "DENY", "Advisor access", "Advisors can only read"
        if not g:
            return "DENY", "Advisor access", "The owner has not given you access"
        if g["state"] == "waiting":
            return "DENY", "Safety wait", "Access starts after the safety wait"
        if act_ not in g["scopes"]:
            return "DENY", "Advisor access", "The owner did not share this"
        return "ALLOW", "Advisor access", "The owner shared this"
    if res["account"] not in sub["accounts"]:
        return "DENY", "Account ownership", "This account belongs to someone else"
    if act_ == "security":
        return "ALLOW", "Own session", "Own session"
    if ctx["device"] == "new" and sub["assurance"] != "mfa":
        return "NEEDS_STEP_UP", "New device", "New device: extra check needed"
    if act_ in ("delegate", "consent", "approve-agent", "reset") and role != "owner":
        return "DENY", "Main owner only", "Only the main owner can do this"
    if act_ == "approve-agent" and res["requested_for"] != sub["id"]:
        return "DENY", "Same person", "Only the person who uses the agent can approve this"
    if act_ == "cosign" and res["started_by"] == sub["id"]:
        return "DENY", "Two people", "The other owner must approve this"
    if act_ == "transfer":
        big, new = res["amount"] > rules["limit"], rules["new_payee_needs_two"] and not res["known_payee"]
        if (big or new) and len(set(res["signed_by"])) < 2:
            return "NEEDS_SECOND_OWNER", "Two people", f"Above {rules['limit']:,}" if big else "New payee"
        return "ALLOW", "Two people", "Two owners signed" if big or new else "Known payee and not above the limit"
    return "ALLOW", "Account ownership", "Own account"


def question(s, action, **resource):
    u = USERS[s["uid"]]
    sub = {"id": s["uid"], "role": u["role"], "accounts": u["accounts"], "assurance": "mfa" if s["mfa"] else "password"}
    if u["role"] == "advisor":
        g = db["grants"].get(s["uid"])
        sub["delegation"] = g and {"scopes": g["scopes"], "state": grant_state(s["uid"])}
    return {"subject": sub, "action": action, "resource": {"account": ACCOUNT, **resource},
            "context": {"device": "new" if s["risky"] else "known"}}


def service(kind, action, user=None, **resource):
    """The same question for a program instead of a person."""
    return {"subject": {**({"on_behalf_of": user} if kind == "agent" else {}),
                        "id": "budgetbee" if kind == "app" else "ai-agent", "role": kind, "consent": db[kind],
                        "scopes": ["statements"] if kind == "app" else ["balance", "statements"]},
            "action": action, "resource": {"account": ACCOUNT, **resource}, "context": {}}


def ask_policy(who, q):
    """Ask, write the answer in the log, and stop here if the answer is no."""
    d, rule, why = evaluate(q)
    log(who, q["action"], d, why, policy=rule, request=q,
        response={"decision": d, "rule": rule, "reason": why, "policy_version": db["policy"]["version"]})
    if d in ("DENY", "NEEDS_STEP_UP"):
        e = Deny(why, 401 if d == "NEEDS_STEP_UP" else 403)
        e.logged = True
        raise e
    return d, why


def decide(s, action, **resource):
    return ask_policy(USERS[s["uid"]]["name"], question(s, action, **resource))


def allowed(s, action):
    d, _, why = evaluate(question(s, action))
    return d == "ALLOW", "" if d == "ALLOW" else why


def directory(who, text, path, value):
    """Shows the kind of update a real user directory would get. Nothing is sent."""
    log(who, "directory-update", "SAVED", text, kind="directory",
        request={"method": "PATCH", "target": "/Users/" + path[0],
                 "body": {"schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
                          "Operations": [{"op": "replace" if value is not None else "remove", "path": path[1],
                                          **({"value": value} if value is not None else {})}]}},
        response={"note": "Example only. Saved in this test bank."})


def app_call(show=False):
    """The budget app asks for payments, like a real outside app. It is checked on every call."""
    q = service("app", "statements")
    d, rule, why = evaluate(q)
    changed = not stream or stream[-1]["ok"] != (d == "ALLOW")
    stream.append({"at": time.time(), "ok": d == "ALLOW", "why": why})
    del stream[:-20]
    if show or changed:
        log("BudgetBee", "statements", d, why, policy=rule, request=q,
            response={"decision": d, "rule": rule, "reason": why, "policy_version": db["policy"]["version"]})
        save()
    return d == "ALLOW"


def app_loop():
    while True:
        with lock:
            app_call()
        time.sleep(8)


def pay(text, amount, how):
    if amount > db["balance"]:
        raise Deny("Not enough money", 400)
    db["balance"] = round(db["balance"] - amount, 2)
    db["history"].insert(0, {"at": time.time(), "text": text, "amount": -amount, "how": how})


def money(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= 1_000_000:
        raise Deny("Enter an amount between 0 and 1,000,000", 400)
    v = round(v, 2)
    if v <= 0:
        raise Deny("Amount is too small", 400)
    return v


def label(v):
    if not isinstance(v, str) or not v.strip() or len(v) > 60:
        raise Deny("Enter a name of 1 to 60 characters", 400)
    return v.strip()


def take(pid, kind):
    for p in db["pending"]:
        if p["id"] == pid and p["kind"] == kind:
            return p
    raise Deny("This request is no longer waiting", 404)


def ask(payee, amount, uid):
    """The agent asks to pay. No money moves until the owner approves."""
    if amount > db["balance"]:
        raise Deny("Not enough money", 400)
    if sum(p["kind"] == "agent" for p in db["pending"]) >= 10:
        raise Deny("Too many agent requests are waiting", 429)
    pid = secrets.token_hex(6)
    db["pending"].append({"id": pid, "kind": "agent", "payee": payee, "amount": amount,
                          "by": "AI agent", "for_id": uid, "why": "Agent payments need your consent"})
    db["asks"] = dict(list(db["asks"].items())[-49:] + [(pid, {"state": "waiting", "for": uid})])
    return pid


def agent_call(name, b):
    """What the real AI agent can do, through the gateway. It can never approve.
    "user" is the OneWelcome user ID from the token that the gateway tool has checked."""
    uid = LINKS.get(b.get("user")) if isinstance(b.get("user"), str) else None
    if name == "status":
        state = db["asks"].get(b.get("id") if isinstance(b.get("id"), str) else "")
        if not uid or not state or state["for"] != uid:
            raise Deny("Unknown request", 404)
        return {"request_id": b["id"], "status": state["state"]}
    if name == "balance":
        ask_policy("AI agent", service("agent", "balance", uid))
        return {"account": ACCOUNT, "balance": db["balance"], "currency": "EUR"}
    if name == "payments":
        ask_policy("AI agent", service("agent", "statements", uid))
        return {"payments": [{k: x[k] for k in ("text", "amount", "how")} for x in db["history"][:20]]}
    if name == "pay":
        payee, amount = label(b.get("payee")), money(b.get("amount"))
        ask_policy("AI agent", service("agent", "pay", uid, payee=payee, amount=amount))
        pid = ask(payee, amount, uid)
        return {"request_id": pid, "status": "waiting",
                "message": "No money has moved. The owner must approve this in the bank."}
    raise Deny("Not found", 404)


def act(s, name, b):
    """Run one action. Returns a short message for the user."""
    me = USERS[s["uid"]]["name"]
    if name == "open":
        page = b.get("page")
        if not isinstance(page, str) or page not in {x for v in PAGES.values() for x in v}:
            raise Deny("Unknown page", 404)
        decide(s, "open-page", page=page)
        if page == "Overview":
            for x in ("balance", "statements"):
                try:
                    decide(s, x)
                except Deny:
                    pass
        return "ALLOW", ""
    if name == "transfer":
        if USERS[s["uid"]]["role"] in ("advisor", "policy manager"):
            decide(s, "transfer")
        amount, payee = money(b.get("amount")), label(b.get("payee"))
        d, why = decide(s, "transfer", amount=amount, payee=payee, known_payee=payee in db["payees"],
                        signed_by=[s["uid"]])
        if amount > db["balance"]:
            raise Deny("Not enough money", 400)
        if d == "NEEDS_SECOND_OWNER":
            if len(db["pending"]) >= 30:
                raise Deny("Too many requests are waiting", 429)
            db["pending"].append({"id": secrets.token_hex(6), "kind": "cosign", "payee": payee, "amount": amount,
                                  "by": me, "by_id": s["uid"], "why": why, "known": payee in db["payees"]})
            return "Waiting", why + ". The other owner must approve"
        pay(payee, amount, "Paid by " + me)
        return "Allowed", why
    if name in ("cosign", "approve-agent"):
        p = take(b.get("id"), "cosign" if name == "cosign" else "agent")
        yes = b.get("ok") is True
        if name == "cosign":
            decide(s, "cosign", payee=p["payee"], amount=p["amount"], started_by=p["by_id"])
            if yes:      # ask again, now with both signatures
                decide(s, "transfer", amount=p["amount"], payee=p["payee"], known_payee=p["known"],
                       signed_by=[p["by_id"], s["uid"]])
        else:
            decide(s, name, payee=p["payee"], amount=p["amount"], started_by="ai-agent",
                   requested_for=p["for_id"])
        if yes:
            pay(p["payee"], p["amount"], f"Paid by {p['by']}, approved by {me}" if name == "cosign"
                else f"Paid by {p['by']}, with consent from {me}")
        if name == "approve-agent":
            db["asks"][p["id"]] = {"state": "paid" if yes else "refused", "for": p["for_id"]}
        db["pending"].remove(p)
        return ("Allowed", "Approved and paid") if yes else ("Refused", "Request refused")
    if name == "delegate":
        uid, scopes = b.get("advisor"), b.get("scopes")
        decide(s, name, advisor=uid if isinstance(uid, str) and uid in USERS else None)
        if not isinstance(uid, str) or USERS.get(uid, {}).get("role") != "advisor":
            raise Deny("Choose an advisor", 400)
        if not isinstance(scopes, list) or not scopes or not all(isinstance(x, str) and x in SCOPES for x in scopes):
            raise Deny("Choose what to share", 400)
        if uid in db["grants"]:
            raise Deny("This advisor already has access", 409)
        db["grants"][uid] = {"scopes": sorted(set(scopes)), "from": time.time() + db["policy"]["cooldown"]}
        directory(me, f"{USERS[uid]['name']} can read: {', '.join(sorted(set(scopes)))}", (uid, "delegatedAccess"),
                  [{"account": ACCOUNT, "scopes": sorted(set(scopes)), "startsAt": int(db["grants"][uid]["from"])}])
        return "Allowed", f"{USERS[uid]['name']} gets access after the safety wait"
    if name == "undelegate":
        uid = b.get("advisor") if isinstance(b.get("advisor"), str) else ""
        decide(s, "delegate", advisor=uid if uid in USERS else None)
        if db["grants"].pop(uid, None) is None:
            raise Deny("No access to remove", 404)
        directory(me, f"{USERS[uid]['name']} has no access now", (uid, "delegatedAccess"), None)
        return "Allowed", "Advisor access removed"
    if name in ("app", "agent"):
        decide(s, "consent", client="budgetbee" if name == "app" else "ai-agent")
        db[name] = b.get("on") is True
        directory(me, f"{'BudgetBee' if name == 'app' else 'AI agent'} consent is {'on' if db[name] else 'off'}",
                  (s["uid"], "consents." + name), db[name] or None)
        if name == "agent" and not db["agent"]:
            db["asks"].update({p["id"]: {"state": "cancelled", "for": p["for_id"]} for p in db["pending"] if p["kind"] == "agent"})
            db["pending"] = [p for p in db["pending"] if p["kind"] != "agent"]
        return "Allowed", "Access is " + ("on" if db[name] else "off")
    if name == "device":
        decide(s, "security")
        s["risky"], s["mfa"] = b.get("risky") is True, False
        return "Allowed", "Device is " + ("new" if s["risky"] else "known")
    if name == "stepup":
        decide(s, "security")
        if b.get("code") != CODE:
            raise Deny("Wrong code", 400)
        s["mfa"] = True
        return "Allowed", "Extra check passed"
    if name == "try-app":       # the budget app syncs now
        decide(s, "consent", client="budgetbee")
        if not app_call(show=True):
            e = Deny("BudgetBee: you stopped its access")
            e.logged = True
            raise e
        return "Allowed", "BudgetBee read your payments"
    if name == "try-agent":     # plays the AI agent
        decide(s, "consent", client="ai-agent")
        ask_policy("AI agent", service("agent", "pay", s["uid"], payee="City Power", amount=96.4))
        ask("City Power", 96.4, s["uid"])
        return "Waiting", "AI agent asks to pay City Power. The owner must approve"
    if name == "policy":
        decide(s, "change-policy")
        limit, wait, two = b.get("limit"), b.get("cooldown"), b.get("new_payee_needs_two")
        if type(limit) is not int or not 0 <= limit <= 1_000_000:
            raise Deny("Limit: a whole number from 0 to 1,000,000", 400)
        if type(wait) is not int or not 0 <= wait <= 86400:
            raise Deny("Safety wait: 0 to 86,400 seconds", 400)
        if type(two) is not bool:
            raise Deny("Choose yes or no for new payees", 400)
        db["policy"] = {"limit": limit, "cooldown": wait, "new_payee_needs_two": two,
                        "version": db["policy"]["version"] + 1}
        log(me, "change-policy", "SAVED", f"Policy version {db['policy']['version']} is live", kind="policy",
            request=dict(db["policy"]))
        return "Allowed", "The new rules work from now on"
    if name == "reset":
        decide(s, "reset")
        db.clear()
        db.update(copy.deepcopy(START))
        stream.clear()
        for x in sessions.values():
            x["risky"] = x["mfa"] = False
        log(me, "reset", "SAVED", "Test data is back to the start", kind="system")
        return "Allowed", "Test data is back to the start"
    raise Deny("Unknown action", 404)


def view(s):
    """Only what this person may see."""
    uid, u = s["uid"], USERS[s["uid"]]
    role, mine = u["role"], ACCOUNT in u["accounts"]
    out = {"user": {"id": uid, "name": u["name"], "role": role}, "risky": s["risky"], "mfa": s["mfa"], "code": CODE,
           "pages": PAGES[role] if mine or role != "owner" else ["Overview", "Transfers"],
           "people": [{"id": i, "name": x["name"], "role": x["role"]} for i, x in USERS.items()],
           "policy": db["policy"], "payees": db["payees"] if mine else []}
    ok, why = allowed(s, "balance")
    out["balance"], out["balanceWhy"] = (db["balance"] if ok else None), why
    ok, why = allowed(s, "statements")
    out["history"], out["historyWhy"] = (db["history"][:30] if ok else None), why
    g = db["grants"].get(uid)
    out["real"] = bool(s.get("sub"))
    out["claims"] = {"sub": s.get("sub") or uid, "name": u["name"], "email": uid + "@example.com", "acr": "mfa" if s["mfa"] else "pwd",
                     "owned_accounts": u["accounts"],
                     "joint_owners": [i for i, x in USERS.items() if mine and i != uid and ACCOUNT in x["accounts"]],
                     "delegated_access": [{"account": ACCOUNT, "scopes": g["scopes"], "state": grant_state(uid)}] if g else []}
    open_ = mine and allowed(s, "statements")[0]
    out["stepup"] = s["risky"] and not s["mfa"]
    if open_ or role == "policy manager":
        out["log"] = db["log"][:60]
    else:
        out["log"] = [] if out["stepup"] else [x for x in db["log"] if x["who"] == u["name"]][:60]
    if mine:
        out.update(pending=db["pending"] if open_ else [], app=db["app"], agent=db["agent"],
                   stream=stream if open_ else [],
                   advisors=[{"id": i, "name": x["name"], "state": grant_state(i),
                              "wait": max(0, int(db["grants"].get(i, {}).get("from", 0) - time.time())),
                              "scopes": db["grants"].get(i, {}).get("scopes", [])}
                             for i, x in USERS.items() if x["role"] == "advisor"])
    return out


def budget(s):
    """What the budget app itself can show. Uses the app's own rights, not the owner's."""
    if s["uid"] != "maya" or not allowed(s, "consent")[0]:
        raise Deny("Sign in to the bank as Maya Lin first")
    ok = evaluate(service("app", "statements"))[0] == "ALLOW"
    return {"client": "budgetbee", "account": ACCOUNT, "consent": ok, "scopes": ["statements"] if ok else [],
            "details": [{"type": "account_information", "actions": ["read_payments"], "locations": [ACCOUNT]}],
            "payments": [{k: x[k] for k in ("at", "text", "amount")} for x in db["history"][:20]] if ok else None,
            "stream": stream}


def fetch(url, form=None):
    req = urllib.request.Request(url, urllib.parse.urlencode(form).encode() if form else None,
                                 {"Accept": "application/json", "User-Agent": "harbour-bank"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read(200_000))


def endpoint(name):
    return fetch(ISSUER + "/.well-known/openid-configuration")[name]


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def signed_in_user(code, flow):
    """Swap the code for an ID token and return the user ID. The token comes straight from
    OneWelcome over HTTPS, so TLS proves who sent it (OpenID Connect Core 3.1.3.7, item 6)."""
    t = fetch(endpoint("token_endpoint"), {"grant_type": "authorization_code", "code": code, "client_id": CLIENT,
                                          "redirect_uri": PUBLIC_URL + "/callback", "code_verifier": flow["verifier"]})
    part = t["id_token"].split(".")[1]
    c = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    aud = c["aud"] if isinstance(c["aud"], list) else [c["aud"]]
    if c["iss"] != ISSUER or aud != [CLIENT] or c["exp"] < time.time() \
            or not hmac.compare_digest(str(c.get("nonce", "")), flow["nonce"]) or not isinstance(c["sub"], str) or not c["sub"]:
        raise ValueError("ID token check failed")
    return c["sub"]


class H(BaseHTTPRequestHandler):
    server_version, sys_version = "bank", ""
    timeout = 20

    def reply(self, status, body, kind="application/json", cookie=None, to=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        for k, v in {"Content-Type": kind, "Content-Length": str(len(data)), "Cache-Control": "no-store",
                     "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                     "X-Robots-Tag": "noindex", "Referrer-Policy": "no-referrer",
                     "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                                                "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"}.items():
            self.send_header(k, v)
        for c in [cookie] if isinstance(cookie, str) else cookie or []:
            self.send_header("Set-Cookie", c)
        if to:
            self.send_header("Location", to)
        self.end_headers()
        self.wfile.write(data)

    def token(self, name="sid"):
        try:
            c = SimpleCookie(self.headers.get("Cookie", "")).get(name)
        except Exception:
            return None
        return c.value if c else None

    def problem(self, status, text):
        page = ("<!DOCTYPE html><meta charset=utf-8><title>Harbour Bank (test)</title>"
                "<body style='font:16px system-ui;max-width:640px;margin:60px auto;padding:0 20px'><h1>Sign-in stopped</h1><p>"
                + html.escape(text) + "</p><p><a href='/'>Back to the bank</a></p>")
        self.reply(status, page.encode(), "text/html; charset=utf-8", cookie="flow=; Path=/; Max-Age=0")

    def start_signin(self):
        flow = {"state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24),
                "verifier": secrets.token_urlsafe(48), "until": time.time() + 600}
        try:
            url = endpoint("authorization_endpoint")
        except (OSError, ValueError, KeyError):
            return self.problem(502, "OneWelcome did not answer. Try again.")
        fid = secrets.token_urlsafe(32)
        with lock:
            while len(flows) >= 200:
                flows.pop(next(iter(flows)))
            flows[fid] = flow
        q = {"response_type": "code", "client_id": CLIENT, "redirect_uri": PUBLIC_URL + "/callback", "scope": "openid",
             "state": flow["state"], "nonce": flow["nonce"], "code_challenge_method": "S256",
             "code_challenge": b64(hashlib.sha256(flow["verifier"].encode()).digest())}
        self.reply(302, b"", cookie=f"flow={fid}; Path=/; Max-Age=600; HttpOnly; Secure; SameSite=Lax",
                   to=url + "?" + urllib.parse.urlencode(q))

    def finish_signin(self, q):
        with lock:
            flow = flows.pop(self.token("flow"), None)
        if not flow or flow["until"] < time.time() or not hmac.compare_digest(q.get("state", "").encode(), flow["state"].encode()):
            return self.problem(400, "This sign-in is too old or was not started here. Start again from the bank.")
        if q.get("iss", ISSUER) != ISSUER or not q.get("code"):
            return self.problem(400, "OneWelcome did not complete the sign-in: " + q.get("error", "no code")[:60])
        try:
            sub = signed_in_user(q["code"], flow)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as e:
            print("sign-in failed:", type(e).__name__, getattr(e, "code", ""), flush=True)
            return self.problem(502, "The bank could not check the sign-in with OneWelcome.")
        uid = LINKS.get(sub)
        with lock:
            if not uid:
                log("Unknown user", "sign-in", "DENY", "OneWelcome user is not linked to a bank customer", kind="check")
                save()
                return self.problem(403, "This OneWelcome user is not linked to a bank customer. User ID: " + sub[:200])
            sessions.pop(self.token(), None)
            while len(sessions) >= 200:
                sessions.pop(next(iter(sessions)))
            tok = secrets.token_urlsafe(32)
            sessions[tok] = {"uid": uid, "risky": False, "mfa": False, "sub": sub}
            log(USERS[uid]["name"], "sign-in", "ALLOW", "Signed in with OneWelcome", kind="check")
            save()
        self.reply(302, b"", to="/", cookie=[f"sid={tok}; Path=/; HttpOnly; Secure; SameSite=Strict", "flow=; Path=/; Max-Age=0"])

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if CLIENT and path == "/login/onewelcome":
            return self.start_signin()
        if CLIENT and path == "/callback":
            return self.finish_signin(dict(urllib.parse.parse_qsl(query)))
        if self.path == "/health":
            return self.reply(200, {"ok": True})
        page = {"/": "index.html", "/budget": "budget.html", "/guide": "guide.html"}.get(self.path)
        if page:
            with open(os.path.join(HERE, page), "rb") as f:
                return self.reply(200, f.read(), "text/html; charset=utf-8")
        if self.path == "/api/budget":
            with lock:
                s = sessions.get(self.token())
                try:
                    if not s:
                        raise Deny("Sign in to the bank as Maya Lin first", 401)
                    status, out = 200, budget(s)
                except Deny as e:
                    status, out = e.status, {"error": str(e)}
                body = json.dumps(out).encode()
            return self.reply(status, body)
        if self.path == "/api/me":
            with lock:
                s = sessions.get(self.token())
                if s:
                    return self.reply(200, view(s))
            return self.reply(200, {"user": None, "people": [{"id": i, "name": u["name"], "role": u["role"], "real": i in REAL} for i, u in USERS.items()]})
        self.reply(404, {"error": "Not found"})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = -1
        if not 0 <= n <= 4096 or self.headers.get_content_type() != "application/json":
            self.close_connection = True
            return self.reply(400, {"error": "Bad request"})
        try:
            b = json.loads(self.rfile.read(n) or b"{}")
            assert isinstance(b, dict)
        except (ValueError, AssertionError, RecursionError):
            return self.reply(400, {"error": "Bad request"})
        if self.path.startswith("/agent/"):
            return self.agent(self.path[7:], b)
        with lock:
            tok = self.token()
            if self.path == "/api/login":
                uid = b.get("user")
                if not isinstance(uid, str) or uid not in USERS:
                    return self.reply(400, {"error": "Choose a person"})
                if uid in REAL:
                    return self.reply(403, {"error": "Sign in with OneWelcome"})
                sessions.pop(tok, None)
                while len(sessions) >= 200:
                    sessions.pop(next(iter(sessions)))
                tok = secrets.token_urlsafe(32)
                sessions[tok] = {"uid": uid, "risky": False, "mfa": False}
                return self.reply(200, {"ok": True}, cookie=f"sid={tok}; Path=/; HttpOnly; SameSite=Strict")
            s = sessions.get(tok)
            if not s:
                return self.reply(401, {"error": "Sign in first"})
            if self.path == "/api/logout":
                sessions.pop(tok)
                return self.reply(200, {"ok": True}, cookie="sid=; Path=/; Max-Age=0")
            if not self.path.startswith("/api/do/"):
                return self.reply(404, {"error": "Not found"})
            name, me = self.path[8:], USERS[s["uid"]]["name"]
            try:
                result, why = act(s, name, b)
                save()
                return self.reply(200, {"result": result, "message": why})
            except Deny as e:
                if e.status != 404 and not e.logged:
                    log(me, name, "REFUSED", str(e), kind="check")
                save()
                return self.reply(e.status, {"error": str(e)})

    def agent(self, name, b):
        # Only the gateway tool may call this: right key, and never through the public tunnel.
        sent = self.headers.get("X-Agent-Key", "").encode("latin-1", "replace")
        if not AGENT_KEY or self.headers.get("Cf-Ray") or not hmac.compare_digest(sent, AGENT_KEY.encode()):
            return self.reply(404, {"error": "Not found"})
        with lock:
            try:
                out = agent_call(name, b)
                status = 200
            except Deny as e:
                out, status = {"error": str(e)}, e.status
                if status != 404 and not e.logged:
                    log("AI agent", name, "REFUSED", str(e), kind="check")
            save()
        self.reply(status, out)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    threading.Thread(target=app_loop, daemon=True).start()
    ThreadingHTTPServer((os.environ.get("BIND", "0.0.0.0"), int(os.environ.get("PORT", "8080"))), H).serve_forever()

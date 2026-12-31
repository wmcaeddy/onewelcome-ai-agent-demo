# AI Agent × OneWelcome — Reproduction Runbook

> Generic, anonymised write-up of a demo setup. All tenant names, domains, IDs and secrets are placeholders. This is a personal demo, not official product documentation.

Step-by-step record of how two AI agents (Claude and Open WebUI) were connected to a test bank, with OneWelcome (OIP) for sign-in and consent, and an open-source gateway in the middle. Use it to rebuild the setup later.

**Want to show it to people?** Follow the [demo script](DEMO.md).

> **Masking:** secrets, tokens and passwords are replaced with `<…>` placeholders. Replace them with your own values.

---

## 0. Overview

**Goal:** a user lets an AI agent work with their bank account, but safely. The agent never gets the user's password, it can only use the tools the user allowed, and it can never move money alone.

| Component | Role |
|---|---|
| **Claude** (custom connector) | The AI agent. It is an MCP client |
| **[Open WebUI](https://github.com/open-webui/open-webui)** v0.14.3 (`open-webui/`) | A second AI agent that you host yourself. You choose the AI model. See section 6b |
| **OneWelcome Access** | OAuth / OIDC server. Signs the user in, asks for consent, issues a short-lived token |
| **[agentgateway](https://agentgateway.dev)** v1.8.1 (open source) | Checks every call: token, scope, tool and amount |
| **bank tool** (`gateway/bank.py`, FastMCP) | Turns allowed tool calls into requests to the bank. Checks the token and the scope again ([section 5b](#5b-the-mcp-server-fastmcp)) |
| **Harbour Bank** (`test-bank/`) | Our own test bank. Fake people, fake money. Has its own rules. The person who uses the agent must also approve its payments |
| **Cloudflare Tunnel** | Gives the gateway and the bank a public HTTPS name. No open ports |

**Why a gateway?** An AI agent can be tricked or can make mistakes. The gateway is one fixed place, outside the agent, that says yes or no. The rules are in a config file, so the bank does not need to know about OAuth or MCP.

**Environment used**

| Item | Value |
|---|---|
| OneWelcome tenant | `<tenant>` (gateway `https://<tenant>.gw.<oip-region-domain>`) |
| Access Admin | `https://<tenant>.gw.<oip-region-domain>/access-admin/` |
| AI gateway (MCP URL) | `https://agentgw.<your-domain>/mcp` |
| Test bank | `https://bank.<your-domain>/` |
| Open WebUI (optional) | `https://chat.<your-domain>/` |
| Host | One small Linux server with Docker |

---

## 1. Architecture

```mermaid
flowchart LR
  U([User<br/>account owner])
  AI["Claude or Open WebUI<br/>AI agent / MCP client"]

  subgraph OIP["OneWelcome (tenant)"]
    ACC["Access<br/>OAuth server<br/>one client per agent<br/>+ one for the bank"]
    IDP["Login flow<br/>password / passkey"]
  end

  subgraph HOST["Docker host (behind a tunnel)"]
    GW["agentgateway<br/>token · scope · tool · amount"]
    TOOL["bank tool<br/>FastMCP"]
    BANK["Harbour Bank<br/>own rules + owner approval"]
  end

  U -- chat --> AI
  AI -- "sign-in + consent (PKCE)" --> ACC
  ACC --> IDP
  AI -- "tool call + access token" --> GW
  GW -. "public keys" .-> ACC
  GW -- "allowed calls only" --> TOOL
  TOOL -- "private network + key" --> BANK
  U -- "sign in with the same user,<br/>approve payment" --> BANK
  BANK -. "sign-in (PKCE)" .-> ACC
```

### Sign-in and tool call

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant AI as AI agent
    participant GW as agentgateway
    participant ACC as OneWelcome Access
    participant T as bank tool
    participant B as Harbour Bank

    AI->>GW: call without token
    GW-->>AI: 401 + link to resource metadata
    AI->>ACC: authorization request (PKCE, scopes, resource)
    ACC->>U: sign in and consent
    ACC-->>AI: access token (JWT, 15 minutes)
    AI->>GW: transfer_funds(100, "Ann") + token
    GW->>GW: signature, issuer, audience, expiry, scope, amount
    GW->>T: call + same token
    T->>T: check the token again
    T->>B: ask to pay, with the user ID (sub) from the token
    B->>B: which customer is this user?
    B-->>AI: waiting, no money has moved (via tool and gateway)
    U->>B: sign in with the same OneWelcome user
    U->>B: open Transfers, click Approve
    AI->>GW: payment_status(request_id)
    GW-->>AI: paid
```

### Who checks what

| Layer | Check | Example that is refused |
|---|---|---|
| OneWelcome | Who is the user? Did they consent? Is this client allowed to ask? | Unknown redirect URL, resource or scope |
| Gateway | Valid token for **this** gateway? Scope fits the tool? Amount from 0 to 500? | A transfer of 5,000. A token for another app |
| Bank tool | Token **and scope** checked a second time | A direct call without a token, or a payment with only `bank:read` |
| Bank | Is the agent's user linked to a customer? Does the owner still allow the agent? Did **the same person** approve this payment? | The agent is signed in as another user. The owner clicked **Stop access** |

---

## 2. Authentication used

| Topic | Choice |
|---|---|
| Flow | OAuth 2.0 authorization code + **PKCE** |
| Client type | Registered by hand in OneWelcome, one per agent. Claude: public client, no secret. Open WebUI: client secret + PKCE |
| Discovery | The gateway answers 401 and points to its protected resource metadata, which names OneWelcome as the authorization server |
| Token | JWT access token, valid 15 minutes, no refresh token |
| Audience | The gateway URL. A token for another app does not work here |
| Scopes | `bank:read` (balance, payments), `bank:pay` (ask for a transfer) |
| Gateway → tool | The user's token is passed on and checked again |
| Tool → bank | Shared key on a private Docker network, plus the user ID (`sub`) from the checked token |
| User → bank website | OpenID Connect with the same OneWelcome tenant, authorization code + PKCE, own client |
| Same person | The bank has a list (`LINKS`) that says which OneWelcome user is which customer. The agent and the website both use it |

---

## 3. OneWelcome setup

### 3.1 Scopes
Console → **Applications → Scopes and claims**

| Scope | Claims | Persistent consent |
|---|---|---|
| `bank:read` | none | on |
| `bank:pay` | none | off |

### 3.2 Web client for the agent
Access Admin → **Configuration → Web clients → Add**. Use one client per AI product, so each one can be stopped alone.

| Setting | Value |
|---|---|
| Name / Client ID | `AI Agent - Claude` / `ai-agent-claude` |
| Authentication | Public (PKCE) |
| Grant type | Authorization code |
| Access token format | JWT |
| Redirect URL | `https://claude.ai/api/mcp/auth_callback` |
| Access token validity | 900 seconds |
| Issue refresh tokens | false |
| Default / Additional scopes | `bank:read` / `bank:pay` |
| Default Audiences | `https://agentgw.<your-domain>/mcp` |
| Additional Resources | `https://agentgw.<your-domain>/mcp` |
| Identity provider | `<agent-idp-id>` (see 3.3) |
| Skip consent page | **false** |

**Second client, for Open WebUI.** Same settings as above, except:

| Setting | Value |
|---|---|
| Name / Client ID | `AI Agent - Open WebUI` / `ai-agent-openwebui` |
| Authentication | Client secret (basic) |
| Redirect URL | `https://chat.<your-domain>/oauth/clients/mcp:bank/callback` |

The word `bank` in the redirect URL is the Connection ID that you set in Open WebUI (section 6b).

**Third client, for the bank website.** This is a normal sign-in, not an agent:

| Setting | Value |
|---|---|
| Name / Client ID | `Harbour Bank` / `harbour-bank` |
| Authentication | Public (PKCE) |
| Grant type | Authorization code |
| Redirect URL | `https://bank.<your-domain>/callback` |
| Scope | `openid` |
| Identity provider | The same one as the agents |
| Issue refresh tokens | false |

### 3.3 Identity provider
Access Admin → **Configuration → Identity providers**. We used a separate provider for the agent, with the normal login pages, so other apps are not touched.

> **Important:** the session webhook behind this provider must return the user's data (`userData`). See section 8.

### 3.4 Test user
1. Register on the login page yourself. Use fake data and no admin rights. For a clear demo, give the user the same name as the bank customer, **Maya Lin**.
2. Open the bank and sign in with OneWelcome. The first time, the bank stops and shows the User ID, because it is not linked yet.
3. Put that ID in `.env`: `LINKS=<user-id>=maya`, and start the bank again.
4. Optional: register a second user and do **not** link it. Use it to show that the bank refuses an agent of another person.

---

## 4. Server setup

### 4.1 Files
```
├── .env.example          # copy to .env
├── DEMO.md               # what to click, type and say in a demo
├── gateway/
│   ├── gateway.tmpl.yaml # the gateway rules
│   ├── bank.py           # MCP tools
│   ├── compose.yaml, Dockerfile
│   ├── up.sh             # start:  ./up.sh agentgw.<your-domain>
│   └── test.sh, test/    # 27 checks with a throwaway key
├── open-webui/           # optional second agent
│   ├── compose.yaml
│   └── first-admin.sh    # run once, makes the admin account
└── test-bank/
    ├── app.py            # the bank; all rules are in evaluate()
    ├── index.html, budget.html, guide.html
    ├── compose.yaml
    └── test.py           # 136 checks
```

### 4.2 Start
```bash
cp .env.example .env && chmod 600 .env    # then fill in your values
docker network create bank-link

cd test-bank
docker compose --env-file ../.env -p test-bank up -d

cd ../gateway
./up.sh agentgw.<your-domain>

# optional: Open WebUI. It asks for the admin email and password
cd ../open-webui
./first-admin.sh
```

### 4.3 Public names (Cloudflare Tunnel)

| Public name | Service |
|---|---|
| `agentgw.<your-domain>` | `http://localhost:3000` |
| `bank.<your-domain>` | `http://localhost:3100` |
| `chat.<your-domain>` (optional) | `http://localhost:3200` |

All services listen on `127.0.0.1` only. The bank refuses its agent door (`/agent/*`) for every request that comes through the tunnel.

> With `BANK_CLIENT` set, linked customers and Maya must sign in with OneWelcome. The other test people can still be chosen from the list by anyone with the link. Without `BANK_CLIENT`, the bank has no real sign-in at all. Keep it for fake data only.

### 4.4 Container security

The gateway, the MCP server and the test bank run with these settings in their `compose.yaml` files:

| Setting | What it does |
|---|---|
| `read_only: true` | The container cannot change its own files |
| `cap_drop: [ALL]` | It has no special system rights |
| `no-new-privileges:true` | A program inside cannot gain more rights |
| `pids_limit`, `mem_limit` | One container cannot use up the server |
| `logging` limits | Log files cannot fill the disk |

Open WebUI needs to write its own data, so it has only `no-new-privileges` and a memory limit.

This protects the containers, not the server. On the server, also allow SSH with keys only and use a firewall. Ports that Docker publishes can bypass `ufw` rules, so keep them on `127.0.0.1`.

---

## 5. Gateway rules

OneWelcome puts the scopes in the token. The gateway checks them on every call, and also checks the amount. Both rules are in [`gateway/gateway.tmpl.yaml`](gateway/gateway.tmpl.yaml).

### 5.1 Scope rule: allow if it matches

```yaml
mcpAuthorization:
  rules:
  - 'mcp.tool.name in ["get_balance", "list_transactions", "payment_status"] && jwt.scope.contains("bank:read")'
  - 'mcp.tool.name == "transfer_funds" && jwt.scope.contains("bank:pay")'
```

| Tool | Needs | Note |
|---|---|---|
| `get_balance`, `list_transactions`, `payment_status` | `bank:read` | Read only |
| `transfer_funds` | `bank:pay` | Up to 500, and the owner must approve |
| `close_account` | — | No rule allows it, so it is always blocked and hidden from the agent |

- If no rule matches, the call is denied.
- The agent does not see tools that it may not use. With only `bank:read`, it never sees `transfer_funds`.
- The bank tool checks the same scope again ([`gateway/bank.py`](gateway/bank.py)). So a call that goes around the gateway still needs the right scope. The amount is checked only in the gateway.

### 5.2 Amount rule: deny if it matches

```yaml
mcpGuardrails:
  processors:
  - kind: expression
    condition: >-
      mcp.params.name == "transfer_funds" &&
      (mcp.params.arguments.amount <= 0 || mcp.params.arguments.amount > 500)
    reject: "Transfers must be between 0 and 500"
    methods:
      tools/call: request
```

- This rule works the other way round: if the condition is true, the call is **denied**.
- If the amount is missing or is text, the call is denied too.
- The limit is only in the gateway, not in OneWelcome. It is per payment, not a daily total. Ten payments of 500 would all pass the gateway, but the owner must still approve each one.

### 5.3 Examples

| Scopes in the token | Call | Result at the gateway |
|---|---|---|
| `bank:read` | `get_balance` | Allowed |
| `bank:read` | `transfer_funds`, 10 | Denied: no scope rule matches |
| `bank:read bank:pay` | `transfer_funds`, 20 | Allowed. The bank then waits for the owner |
| `bank:read bank:pay` | `transfer_funds`, 500 | Allowed. The bank then waits for the owner |
| `bank:read bank:pay` | `transfer_funds`, 501 | Denied: "Transfers must be between 0 and 500" |
| `bank:read bank:pay` | `close_account` | Denied: no scope rule matches |

`gateway/test.sh` checks all six examples with test tokens.

### 5.4 These rules are static

The decision is made on every call, but the rules are fixed. They are the same for all users and agents. To change one, edit the file and run `gateway/up.sh` again. For rules that depend on the user, the agent or the total paid today, use a central policy service (see [open items](#9-open-items)).

---

## 5b. The MCP server (FastMCP)

The agent speaks MCP, but the bank has only a web API. [FastMCP](https://gofastmcp.com), an open-source Python framework, connects the two. All the code is in [`gateway/bank.py`](gateway/bank.py).

`Agent → agentgateway → MCP server (FastMCP) → Harbour Bank`

**Publish a tool.** A small Python function becomes an MCP tool:

```python
mcp = FastMCP("demo-bank", auth=auth)

@mcp.tool
def get_balance() -> dict:
    """Get the Harbour Bank test account balance."""
    return bank("bank:read", "balance")
```

The agent sees only the name, the inputs and the description. It never sees the code or the bank's address.

**Check the token, then call the bank.** Every bank tool uses the same steps (shortened):

```python
auth = JWTVerifier(jwks_uri=..., issuer=..., audience=...)   # signature, issuer, audience, expiry

if not token or scope not in token.scopes:
    raise ToolError(...)
user = token.claims.get("sub")
httpx.post(f"{BANK_URL}/agent/{name}", json={**body, "user": user}, headers={"X-Agent-Key": ...})
```

- The user ID comes from the token, not from the agent. So the agent cannot ask for another user's account.
- The bank also asks for a key that only the MCP server has.

| | agentgateway | MCP server (FastMCP) |
|---|---|---|
| Job | Guards the door | Translates MCP calls into bank requests |
| Decides | Who may call which tool, and the amount limit | What each tool does |
| We wrote | Settings only | A short Python file |
| Public | Yes, through the tunnel | No, it has no public port |

If an application already has its own MCP server, you do not need this part. Put the gateway in front of that server.

---

## 6. Connect Claude

1. Claude → **Settings → Connectors → Add custom connector**.
2. URL: `https://agentgw.<your-domain>/mcp`
3. Advanced settings → OAuth Client ID: `ai-agent-claude`. Leave the secret empty.
4. Click **Connect**, sign in on the OneWelcome page and accept the consent.
5. Try: *"What is my balance?"*, then *"Pay 100 to Ann"*, then *"Pay 5,000 to Ann"*.

---

## 6b. Connect Open WebUI

**AI model** (Settings → Connections → **+** → OpenAI-Compatible, Chat Completions)

1. Enter the address of your model provider and your own API key. We used OpenRouter: `https://openrouter.ai/api/v1`.
2. Under **Advanced → Model IDs**, add only the models you want. The model must support **tool calling**.

**Bank tool** (Settings → Integrations → Connectors → Add)

| Field | Value |
|---|---|
| Type | MCP (Streamable HTTP) |
| Name | Harbour Bank |
| **Connection ID** | `bank`. It fills in by itself from the name, so check it before you save |
| URL | `https://agentgw.<your-domain>/mcp` |
| Authentication | OAuth 2.1 (Static) |
| Client ID / secret | `ai-agent-openwebui` / the secret from OneWelcome |

**Try it**

1. Start a chat, then **+ → Tools → Harbour Bank**. The OneWelcome sign-in page opens. Sign in and accept the consent.
2. *"Show my balance."*
3. *"Pay EUR 20 to City Power."* The status is `waiting`, and no money has moved.
4. In the bank, choose **Sign in with OneWelcome** as **the same user**, open **Transfers** and click **Approve**.
5. *"Check the payment status and my balance."* The payment is now `paid`.

**Before a demo, or to change user:** OneWelcome remembers the sign-in for each client in the browser. If another user connected the agent before, that user can be used again without a question.

1. Open a new Incognito window and sign in to Open WebUI.
2. Open `https://chat.<your-domain>/oauth/clients/mcp:bank/authorize` and sign in as the right user.
3. Sign in to the bank as the same user. It asks separately, because it is another client.

Always start from the app. A sign-in address copied to another window fails with `invalid_session`.

> Your prompts and the bank's answers go to the model provider. Use fake data only.

---

## 7. Verification

### Automatic tests
```bash
python3 test-bank/test.py     # bank rules, no Docker needed
gateway/test.sh               # gateway rules, in a separate test stack
```

| Test | Expected |
|---|---|
| Read with `bank:read` | Allowed |
| Transfer 100 or 500 | Accepted, status `waiting`, balance not changed |
| Transfer 501, -5, no amount, or text | Denied |
| Transfer without `bank:pay` | Denied |
| `close_account` | Denied |
| No token, expired token, wrong audience, wrong issuer, wrong signing key | 401 |
| Bank tool called directly without a token | 401 |
| Bank tool called directly with the wrong scope | Denied: "The token does not have the scope …" |
| Agent signed in as a user who is not linked | Balance and payment denied |
| Another person tries to approve the agent's payment | Denied |

### What was tested, and how

| Test | Status |
|---|---|
| 136 bank checks and 27 gateway checks on the server | Passed |
| Second scope check in the bank tool | Passed with throwaway keys. With a real OneWelcome sign-in, reading the balance passed; a payment has not been repeated yet |
| Sign-in from Claude through OneWelcome | Passed |
| Claude reads balance and payments | Passed, with the first version of the demo (sample data inside the bank tool) |
| Claude: transfer of 5,000 | Denied by the gateway, same first version |
| Open WebUI: transfer of 5,000 | Denied in a demo run. The gateway log was not checked |
| **Stop access** in the bank, then a call from Open WebUI | Not tested live yet. The rule itself is in the bank tests |
| Open WebUI → OneWelcome sign-in → gateway → Harbour Bank → owner approval | Passed. The agent asked for €20, the owner approved, and the balance went from 18,200 to 18,180 |
| Same chain with **one OneWelcome user** for the agent and the bank website | Passed. Same amounts, status `paid` in the agent and in the bank |
| Agent signed in as another OneWelcome user, bank open as Maya | Refused by the bank: "not linked to a bank customer" |
| Claude → gateway → Harbour Bank → owner approval | Each part is tested. The full chain with a real Claude sign-in is **not tested yet** |
| Open WebUI files in this repository | Adapted from the running setup (names moved to `.env`). This exact version has **not been run yet** |
| Real token with `bank:read` only | Not tested yet (tested with a throwaway key) |

---

## 8. Lessons learned

| Problem | Cause and fix |
|---|---|
| Sign-in from Claude failed after the passkey was accepted | Most likely, the session webhook of the first identity provider did not return `userData`. A separate provider with a webhook that does return it fixed the sign-in |
| Gateway could not use the default key address | Set the JWKS URL by hand (`…/oauth/v1/keys`) |
| Token audience | Set both *Default Audiences* and *Additional Resources* to the gateway URL. Do not switch off the audience check |
| Open WebUI sign-in goes to the wrong callback | The Connection ID is part of the redirect URL. It must match the one in OneWelcome |
| Client secret method | By its source code, Open WebUI sends the secret in the request body. The OneWelcome client was set to "basic", and the sign-in still worked |
| A free AI model returned errors | One free model failed twice, although its uptime was listed as 100%. Keep a second model, and test just before a demo |
| An agent that can pay by itself is a risk | The agent can only **ask**. The owner approves in the bank, outside the chat |
| The agent and the approval could belong to different people | The first version showed every agent user the same account. Now the bank compares the OneWelcome user of the agent with the user who approves |
| The agent used an old user, although the bank was open as Maya | OneWelcome remembers the sign-in per client. Use a new Incognito window to change user (section 6b) |
| A co-owner could approve their own large payment (bug in our bank) | The bank now needs two different people, and a test checks this |

---

## 9. Open items

- [x] Test the full chain with an owner approval (Open WebUI).
- [ ] Test the same chain with Claude.
- [x] Add OneWelcome sign-in to the test bank.
- [x] Link the agent's `sub` to a bank customer, and let only the same person approve.
- [ ] Link users without a config file, for example with a step in the bank where the customer links their own sign-in.
- [ ] Stop an issued token at once. A JWT works until it expires (15 minutes) unless it is checked live, for example with token introspection. In the bank, **Stop access** already works at once.
- [ ] Try a central policy service instead of rules in the gateway config.
- [ ] Measure the delay that the gateway adds.
- [x] Connect a second AI client with its own client ID (Open WebUI).

---

## 10. Rollback quick reference

| Change | Undo |
|---|---|
| Stop the agent only | Bank → Security and apps → **Stop access** for the AI agent |
| Stop all agent sign-ins | Access Admin → Web clients → disable or delete `ai-agent-claude` and `ai-agent-openwebui` |
| Bank sign-in with OneWelcome | Empty `BANK_CLIENT` in `.env`, start the bank again, then delete the client `harbour-bank` |
| Open WebUI | `cd open-webui && docker compose --env-file ../.env -p open-webui down` (add `-v` to delete its data too) |
| Gateway | `docker rm -f agent-gw-gateway-1 agent-gw-bank-1` |
| Bank | `cd test-bank && docker compose --env-file ../.env -p test-bank down` |
| Public names | Remove the tunnel routes |
| Scopes and identity provider | Delete them after the client is gone |

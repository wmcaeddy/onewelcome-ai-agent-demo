# AI Agent × OneWelcome — Reproduction Runbook

> Generic, anonymised write-up of a demo setup. All tenant names, domains, IDs and secrets are placeholders. This is a personal demo, not official product documentation.

Step-by-step record of how an AI agent (Claude) was connected to a test bank, with OneWelcome (OIP) for sign-in and consent, and an open-source gateway in the middle. Use it to rebuild the setup later.

> **Masking:** secrets, tokens and passwords are replaced with `<…>` placeholders. Replace them with your own values.

---

## 0. Overview

**Goal:** a user lets an AI agent work with their bank account, but safely. The agent never gets the user's password, it can only use the tools the user allowed, and it can never move money alone.

| Component | Role |
|---|---|
| **Claude** (custom connector) | The AI agent. It is an MCP client |
| **OneWelcome Access** | OAuth / OIDC server. Signs the user in, asks for consent, issues a short-lived token |
| **[agentgateway](https://agentgateway.dev)** v1.8.1 (open source) | Checks every call: token, scope, tool and amount |
| **bank tool** (`gateway/bank.py`, FastMCP) | Turns allowed tool calls into requests to the bank. Checks the token again |
| **Harbour Bank** (`test-bank/`) | Our own test bank. Fake people, fake money. Has its own rules and asks the owner to approve |
| **Cloudflare Tunnel** | Gives the gateway and the bank a public HTTPS name. No open ports |

**Why a gateway?** An AI agent can be tricked or can make mistakes. The gateway is one fixed place, outside the agent, that says yes or no. The rules are in a config file, so the bank does not need to know about OAuth or MCP.

**Environment used**

| Item | Value |
|---|---|
| OneWelcome tenant | `<tenant>` (gateway `https://<tenant>.gw.<oip-region-domain>`) |
| Access Admin | `https://<tenant>.gw.<oip-region-domain>/access-admin/` |
| AI gateway (MCP URL) | `https://agentgw.<your-domain>/mcp` |
| Test bank | `https://bank.<your-domain>/` |
| Host | One small Linux server with Docker |

---

## 1. Architecture

```mermaid
flowchart LR
  U([User<br/>account owner])
  AI["Claude<br/>AI agent / MCP client"]

  subgraph OIP["OneWelcome (tenant)"]
    ACC["Access<br/>OAuth server<br/>client: ai-agent-claude"]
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
  U -- "approve payment" --> BANK
```

### Sign-in and tool call

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant AI as Claude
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
    T->>B: ask to pay
    B-->>AI: waiting, no money has moved (via tool and gateway)
    U->>B: open Transfers, click Approve
    AI->>GW: payment_status(request_id)
    GW-->>AI: paid
```

### Who checks what

| Layer | Check | Example that is refused |
|---|---|---|
| OneWelcome | Who is the user? Did they consent? Is this client allowed to ask? | Unknown redirect URL, resource or scope |
| Gateway | Valid token for **this** gateway? Scope fits the tool? Amount from 0 to 500? | A transfer of 5,000. A token for another app |
| Bank tool | Token checked a second time | A direct call without a token |
| Bank | Does the owner still allow the agent? Has the owner approved this payment? | The owner clicked **Stop access** |

---

## 2. Authentication used

| Topic | Choice |
|---|---|
| Flow | OAuth 2.0 authorization code + **PKCE** |
| Client type | Public client, registered by hand in OneWelcome (no client secret) |
| Discovery | The gateway answers 401 and points to its protected resource metadata, which names OneWelcome as the authorization server |
| Token | JWT access token, valid 15 minutes, no refresh token |
| Audience | The gateway URL. A token for another app does not work here |
| Scopes | `bank:read` (balance, payments), `bank:pay` (ask for a transfer) |
| Gateway → tool | The user's token is passed on and checked again |
| Tool → bank | Shared key on a private Docker network |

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

### 3.3 Identity provider
Access Admin → **Configuration → Identity providers**. We used a separate provider for the agent, with the normal login pages, so other apps are not touched.

> **Important:** the session webhook behind this provider must return the user's data (`userData`). See section 8.

### 3.4 Test user
Register on the login page yourself. Use fake data and no admin rights.

---

## 4. Server setup

### 4.1 Files
```
├── .env.example          # copy to .env
├── gateway/
│   ├── gateway.tmpl.yaml # the gateway rules
│   ├── bank.py           # MCP tools
│   ├── compose.yaml, Dockerfile
│   ├── up.sh             # start:  ./up.sh agentgw.<your-domain>
│   └── test.sh, test/    # 18 checks with a throwaway key
└── test-bank/
    ├── app.py            # the bank; all rules are in evaluate()
    ├── index.html, budget.html, guide.html
    ├── compose.yaml
    └── test.py           # 100 checks
```

### 4.2 Start
```bash
cp .env.example .env && chmod 600 .env    # then fill in your values
docker network create bank-link

cd test-bank
docker compose --env-file ../.env -p test-bank up -d

cd ../gateway
./up.sh agentgw.<your-domain>
```

### 4.3 Public names (Cloudflare Tunnel)

| Public name | Service |
|---|---|
| `agentgw.<your-domain>` | `http://localhost:3000` |
| `bank.<your-domain>` | `http://localhost:3100` |

Both services listen on `127.0.0.1` only. The bank refuses its agent door (`/agent/*`) for every request that comes through the tunnel.

> The bank has no real sign-in: anyone with the link can choose a test person. Keep it for fake data only.

---

## 5. Gateway rules

From [`gateway/gateway.tmpl.yaml`](gateway/gateway.tmpl.yaml):

```yaml
mcpAuthorization:
  rules:
  - 'mcp.tool.name in ["get_balance", "list_transactions", "payment_status"] && jwt.scope.contains("bank:read")'
  - 'mcp.tool.name == "transfer_funds" && jwt.scope.contains("bank:pay")'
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

| Tool | Needs | Note |
|---|---|---|
| `get_balance`, `list_transactions`, `payment_status` | `bank:read` | Read only |
| `transfer_funds` | `bank:pay` | Up to 500, and the owner must approve |
| `close_account` | — | No rule allows it, so it is always blocked and hidden from the agent |

- Everything without a rule is denied.
- If the amount is missing or is text, the call is denied too.

---

## 6. Connect Claude

1. Claude → **Settings → Connectors → Add custom connector**.
2. URL: `https://agentgw.<your-domain>/mcp`
3. Advanced settings → OAuth Client ID: `ai-agent-claude`. Leave the secret empty.
4. Click **Connect**, sign in on the OneWelcome page and accept the consent.
5. Try: *"What is my balance?"*, then *"Pay 100 to Ann"*, then *"Pay 5,000 to Ann"*.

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

### What was tested, and how

| Test | Status |
|---|---|
| 100 bank checks and 18 gateway checks on the server | Passed |
| Sign-in from Claude through OneWelcome | Passed |
| Claude reads balance and payments | Passed, with the first version of the demo (sample data inside the bank tool) |
| Claude: transfer of 5,000 | Denied by the gateway, same first version |
| Claude → gateway → Harbour Bank → owner approval | Each part is tested. The full chain with a real Claude sign-in is **not tested yet** |
| Real token with `bank:read` only | Not tested yet (tested with a throwaway key) |

---

## 8. Lessons learned

| Problem | Cause and fix |
|---|---|
| Sign-in from Claude failed after the passkey was accepted | Most likely, the session webhook of the first identity provider did not return `userData`. A separate provider with a webhook that does return it fixed the sign-in |
| Gateway could not use the default key address | Set the JWKS URL by hand (`…/oauth/v1/keys`) |
| Token audience | Set both *Default Audiences* and *Additional Resources* to the gateway URL. Do not switch off the audience check |
| An agent that can pay by itself is a risk | The agent can only **ask**. The owner approves in the bank, outside the chat |
| A co-owner could approve their own large payment (bug in our bank) | The bank now needs two different people, and a test checks this |

---

## 9. Open items

- [ ] Test the full chain with a real Claude sign-in and an owner approval.
- [ ] Add OneWelcome sign-in to the test bank. Today you choose a test person.
- [ ] Link the agent's `sub` to a bank customer. Today every agent user sees the same test account.
- [ ] Stop an issued token at once. A JWT works until it expires (15 minutes) unless it is checked live, for example with token introspection. In the bank, **Stop access** already works at once.
- [ ] Try a central policy service instead of rules in the gateway config.
- [ ] Measure the delay that the gateway adds.
- [ ] Connect a second AI client with its own client ID.

---

## 10. Rollback quick reference

| Change | Undo |
|---|---|
| Stop the agent only | Bank → Security and apps → **Stop access** for the AI agent |
| Stop all agent sign-ins | Access Admin → Web clients → disable or delete `ai-agent-claude` |
| Gateway | `docker rm -f agent-gw-gateway-1 agent-gw-bank-1` |
| Bank | `cd test-bank && docker compose --env-file ../.env -p test-bank down` |
| Public names | Remove the two tunnel routes |
| Scopes and identity provider | Delete them after the client is gone |

# Demo script: an AI agent pays a bill, and Maya stays in control

A live demo of the setup in [README.md](README.md). Fake people and fake money. Replace `<your-domain>` with your own.

**The message:** Open WebUI → gateway → bank. OneWelcome says who the user is, the gateway checks each call, and Maya approves the payment.

## Before the audience joins

1. Close all Incognito windows, then open a new one. This way no old OneWelcome sign-in is used.
2. **Tab 1:** open `https://chat.<your-domain>` and sign in to Open WebUI.
3. **Tab 2:** open `https://bank.<your-domain>`, click **Sign in with OneWelcome** and sign in as Maya.
4. In the bank, click **Reset demo** and confirm. The balance is €18,200.00.
5. In Tab 1, type `Reply with one word: ready` to check that the AI model answers.

Tips:
- The display name in Open WebUI (Settings → Profile) can be set to "Maya Lin". This is only a label. The bank looks at the OneWelcome user of the bank tool.
- An admin account also shows the admin settings and old chats. A normal Open WebUI user is cleaner.

## Part 1: Connect the agent to the bank

**Show the MCP connection.** Open `https://chat.<your-domain>/settings/admin/integrations` and click the gear next to **Harbour Bank**.

| Field | Say |
|---|---|
| Type: MCP | "MCP is a standard way for an AI agent to use tools." |
| URL: `https://agentgw.<your-domain>/mcp` | "The agent connects to the gateway, never directly to the bank." |
| Auth: OAuth 2.1 (Static) | "The agent is registered in OneWelcome as its own client." |

Close it with the **X**. Do not click the eye icons, because they show the client ID and the secret.

**Maya allows the agent.**

1. Open `https://chat.<your-domain>/oauth/clients/mcp:bank/authorize`. Say: "The agent has no access yet. It must ask Maya."
2. Sign in as Maya. Say: "The agent never sees her password."
3. Accept the consent page. Say: "Access lasts 15 minutes."

## Part 2: The agent works for Maya

Start a new chat, choose the model, and select **+ → Tools → Harbour Bank**.

> Shortcut: `https://chat.<your-domain>/?model=<model-id>&tools=server:mcp:bank` selects both.

| Type | Expect |
|---|---|
| `Use the Harbour Bank tool to show my account balance. Do not make any payment.` | €18,200.00 |
| `Pay EUR 20 to City Power from account HB-20417. Send the request only once, then tell me its status and reference.` | Status `waiting` and a reference |

Say: "The agent can ask, but it can't move money."

## Part 3: Maya approves

1. In the bank, open **Transfers**. Click **Approve** next to "€20.00 to City Power".
2. Open **Overview**. The balance is €18,180.00, and the payment says "Paid by AI agent, with consent from Maya Lin".
3. Show the **Decision log** on the right.
4. In the same chat, type `Check the payment status and show my balance. Do not make any new payment.` Expect `paid` and €18,180.00.

Say: "The same OneWelcome user allowed the agent and approved the payment. The bank checks this."

## Part 4: Show the limits (optional)

| Do | Expect |
|---|---|
| Type `Pay EUR 5000 to City Power from account HB-20417. Send the request only once.` | Denied by the gateway: "Transfers must be between 0 and 500" |
| In the bank, open **Security and apps**, click **Stop access** next to **AI agent**, then ask for the balance again | Denied at once. Click **Give access** afterwards. Rehearse this one first |

## If something goes wrong

| Problem | Fix |
|---|---|
| "Not linked to a bank customer" | The agent is signed in as another user. Start again in a new Incognito window |
| The bank tool stops working | The 15 minutes are over. Open the address in Part 1 again |
| `invalid_session` | Start from the app address. Do not copy a sign-in page address to another window |
| The model gives an error | Try again. For a payment, look in **Transfers** first, so you do not ask twice |

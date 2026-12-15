# Hosted CinterForge accounts and one-time commerce

This is an independently testable Python service within CinterForgeServer, not a replacement for the local Terminal HTTP/PTY listener or UCREG's existing Registry. The development launcher binds to loopback and permits only Stripe test mode. It does not start or modify the production site, create live accounts or initiate charges. The service is not yet ready for public deployment.

## Account and namespace contract

The automatically assigned, immutable **CinterForge ID** is the account key. Its default publisher code is the same value; a registered account can reserve a different six-character code for subsequent Card creation. One code is active at a time. All prior codes retain permanent ownership, even when a paid entitlement is revoked. Never change an issued UCI. New codes are six ASCII uppercase letters/digits beginning with a letter; the initial letter keeps the new namespace outside the existing numeric-leading Steam base62 encoding of unsigned 32-bit IDs. Existing machine-name and Registry publisher codes can also be six alphanumeric characters: the operator must supply a complete reservation inventory, not merely the three built-in TCG publishers. Case-insensitive collisions are rejected. The proposed name rules (NFKC, casefolded uniqueness, 1–64 characters and restricted punctuation) are server enforced; review reserved names, legacy names and internationalization before deployment.

An explicit new database is initialized only once. SQLite is the transactional reference implementation for this isolated service. Before production, establish one authoritative namespace with the existing Registry (including MySQL catalog and publisher archives); import/reserve existing codes and historical names, and prevent legacy writers from independently issuing conflicting codes. Do not run this initialization against the production catalog or interpret a missing legacy inventory as an empty Registry. The test database is not a substitute for the existing catalog.

Anonymous enrollment uses a client-generated cryptographically random 256-bit credential (64 lowercase hexadecimal characters) stored securely *before* enrollment; repeating that credential returns the same account. Only its SHA-256 digest is persisted on the server. Knowing a CinterForge ID does not authenticate anyone. First launch requires a network connection to reserve the ID; subsequent local use is intended to be offline. Real WebApp and Swift credential/session storage, browser secure cookies, device credential revocation/recovery workflows and verified federated sign-in are not yet connected. The public API deliberately has no provider-subject linking endpoint. `bind_verified_identity` is an internal method requiring proof of provider ownership and link intent from a future verified callback. The five supported provider keys are `steam`, `microsoft`, `apple`, `google`, `discord`. Minecraft UUID/XUID verification remains a separate adapter.

The internal `sign_in_verified_identity(provider, subject, device_token)` method resolves an already-linked identity and transactionally attaches a fresh device credential to that same permanent CinterForge ID. The trusted provider callback must verify both provider proof and the device-bound sign-in intent before calling it. Repeat issuance for the same active credential is idempotent; revoked credentials, unknown identities and credentials belonging to another account are rejected. No account, publisher code or entitlement is created by returning sign-in. A desktop or phone that already enrolled anonymously must use a distinct credential for returning sign-in; consolidation of two existing IDs, including their assets and purchases, is not implemented and must not happen silently. The public HTTP surface is unchanged. Provider callbacks and secure client storage still need implementation.

Registered users can edit the active identity's display name and description without consuming any code credit. Historical display names are reserved to the owning account. Portrait and asset-package editing belongs to the existing Card IO/template infrastructure, not yet integrated here. First custom code is free; subsequent new codes consume one paid order exactly once. Switching an available, already owned code is free. `max_codes` is an explicitly configured limit, including the automatic code (ten total in the current test configuration); final allowance and price can be reviewed before release. Profile edits are not metered. Refunds/disputes revoke the purchased grant, not the publisher's historical ownership; a revoked code cannot be selected again. If the active code is revoked, it remains visible as unavailable until the user explicitly chooses an available code; no hidden code switch. The future Card writer must honor availability when connected.

## Development API

All account requests except public publisher lookup and Stripe webhook require `Authorization: Bearer <credential>`. Use HTTPS in any non-loopback deployment. All responses are JSON with `Cache-Control: no-store`. Do not expose legacy process-wide local runtime APIs to remote accounts.

| Method | Path | Body / purpose |
|---|---|---|
| POST | `/api/v1/accounts/enroll` | Credential in Authorization header; idempotent anonymous enrollment |
| GET | `/api/v1/accounts/me` | Account state, linked provider names, codes, free allowance, credits, paid licenses |
| PATCH | `/api/v1/accounts/profile` | `display_name`, `description` |
| POST | `/api/v1/accounts/publisher-codes` | `code` — reserve and select a new code |
| PUT | `/api/v1/accounts/active-publisher` | `code` — select an owned available code |
| GET | `/api/v1/publishers/{code}` | New public publisher profile only; no private provider IDs or credentials |
| POST | `/api/v1/commerce/checkout` | `sku` — server creates order and hosted Checkout URL |
| GET | `/api/v1/commerce/orders/{order_id}` | Authenticated order status; never another account's order |
| POST | `/api/v1/commerce/stripe-webhook` | Raw signed Stripe event; not authenticated by a user token |

New public publisher lookup must be routed additively. It cannot replace legacy `/api/assets.php`, `/api/search.php`, existing UCI URL resolution or Identifire publisher archives. Reserved legacy codes are not new-service profiles. Their existing resolution must remain unchanged. Full Registry browsing (existing publishers, search, previews, downloads, recognition and acquisition) and Minecraft Card publication/discovery remain release acceptance gates.

## Stripe contract

The server selects the Stripe Price ID and entitlement kind from an explicit product catalog. Client-supplied price/owner values do not affect the order. The order's account key is the immutable CinterForge ID; a browser redirect never grants a product. Checkout uses Stripe's hosted page for one-time payment; the customer is never asked to send payment details to CinterForge. Signed webhooks are verified against the original body with a 300-second timestamp tolerance; the service retrieves the actual Checkout Session, line items and expanded PaymentIntent/latest charge, checks mode, account, metadata, quantity and expected price, and transactionally records fulfillment. Duplicate events and duplicate product checkouts are rejected or idempotent as appropriate. An expired/failed pending checkout may be replaced by explicit user action. A transport error is reported; an unresolved pending order requires operator reconciliation rather than automatic retry. The development policy revokes a grant on any refund or dispute, preserves the code reservation, and does not automatically restore a revoked grant; confirm this policy, partial refunds and dispute resolution workflow before release. Corporate support Payment Links are unrelated to these orders. Cloudflare and InterServer remain independently billed providers.

Test-mode-only config fields: `live: false`, `api_version` (actual Stripe account version selected by operator), HTTPS `return_url`, and `catalog` mapping SKU to `kind` (`license` or `publisher_code`) and actual test `price_id`. Environment variables `CINTERFORGE_STRIPE_SECRET_KEY` and `CINTERFORGE_STRIPE_WEBHOOK_SECRET` hold test credentials; never check them in. No test or live prices are fabricated. Only the configured return URL is sent to Stripe. Store-channel entitlement adapters are still required, not bypassed by this development endpoint.

## Test and run

From the existing repository's parent directory, preserving the calling shell's working directory:

```sh
(cd CinterForgeServer && python -m unittest cf.hosted.test_hosted -v)
```

For explicit local development, prepare a **new** database path and an audited JSON array of legacy six-character codes (at least `WIZCST`, `POKEMN`, `KONAMI`, and the complete inventory of other reserved codes). Use actual absolute paths, not a production database:

```sh
(cd CinterForgeServer && python -m cf.hosted initialize --database /absolute/path/accounts-test.sqlite3 --reserved-codes /absolute/path/legacy-codes.json --max-codes 10)
(cd CinterForgeServer && python -m cf.hosted serve-test --database /absolute/path/accounts-test.sqlite3 --port 20880)
```

Port 20880 is an example explicitly selected by the operator, not a new fixed product port. `--commerce-config` enables test Checkout with actual test credentials. No public provider-link route or artificial demo account is available; integration tests inject explicitly simulated verified subjects. For real connected sign-in, implement verified provider callbacks and account recovery, then test with fresh accounts, existing linked identities and real Stripe test webhooks. Before public deployment, complete HTTPS gateway/rate limits, credential rotation/session expiry, CSRF/CORS policy, encrypted secret storage, account recovery, namespace inventory/cutover, backups, auditing, refund policy and application/store adapters. Never deploy this loopback launcher as a public service. The ordinary owner `./Cinter` lifecycle and hosting integration are not changed by this source checkpoint.

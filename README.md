# CinterForge WebApp


### Integrated WebApp and Converter 

The integrated release lifecycle historically consumed CinterForgeWebApp through `cinterforge_website`; standalone live Hugo development is now owned by CinterForgeWebApp (see below). Converter owns Conversion Queue and Asset Search; the current frontend producer is `./CC build web` from Converter. The standard `./Cinter` Converter lifecycle and automatic WebApp consumption are planned, not delivered: current tests explicitly exclude the Converter vendor artifact and sibling build. Plugins invokes only Converter `setup-databases`, `databases`, `test-databases`; it does not build the frontend or native engine. Restore integration and acceptance before exposing the workspace. Target loopback Converter service: 20340, shared RuntimeEnv, native job/progress/cancel/error plumbing. Voxel owns Assets Report, Blockify, Assets commands and Terrain Atelier. Reuse local pinned Babylon, not CDN copies. Converter must consume independently installed provider indexes rather than bundle a unified search DB. Legacy CreativeSuite output paths and native packaging still need migration. No installed app writes into developer Builds.

### Product ownership and packaging

Free CinterForge Terminal includes IF/retro games, Computer Museum, Collection, Cinter (built-in Pleias) and baseline Forge. Permanent Desktop workspaces: Terminal (default), Collection, Forge, Cinter and Registry where configured; dynamic native sessions remain. Registry discovery is distinct from Identifire recognition. Paid workspaces require installation and entitlement; paid unentitled commands hidden, entitled uninstalled and free uninstalled commands visible disabled, installed authorized commands enabled. Catalog lists every product, including Coming Soon. No fabricated purchases or entitlements. Commercial Installer Cards enable bundled software without a second payload Card.

| SKU ID | Scope |
|---|---|
| `CinterForgeCode` | IDE with embedded Terminal |
| `CinterForgeConverter` | Conversion Queue (landing), Asset Search, shared native conversion engine |
| `CinterForgePublisher` | CraftMaster and CraftMaster commands |
| `CinterForgeVoxel` | Assets Report (landing), Voxel editor, Blockify, all Assets commands, Terrain Atelier |
| `CinterForgeDesignerBundle` | Named bundle; exact grants pending approval |
| `CinterForgeDeveloperBundle` | Named bundle; exact grants pending approval |
| `CinterForgeUltimate` | Named bundle; exact grants pending approval |

Prices, bundle membership and release dates are not approved; the earlier $10 assumptions are financial-model placeholders only. Content Packs and paid Companion are separate. Stable CinterForge IDs, not Steam App IDs, determine product identity. Account/commerce comes after free Terminal acceptance. General-purpose conversion expansion follows Terminal and Companion.

## Standalone live Hugo development

CinterForgeWebApp owns the shared Hugo frontend, including the UCReg workspace. The local browser uses the same WebApp source as Terminal. UCReg's Python account and Registry service lives in the sibling CinterForgeServer repository; neither `ucreg_website` nor `cinterforge_website` is needed to launch the live development shell. The legacy UCReg checkout is read-only migration input until its remaining functionality and data are migrated and tested; no changes there are required to run or test this application. The marketing site is a separate product.

From the Terminal checkout, the ordinary developer workflow is `git pull --ff-only` then `./Cinter all dev`. The lifecycle prepares the shared UCReg account environment and database automatically. Open the native development app, or quit it and use `./Cinter run local` from Terminal (delegates to the WebApp owner). The WebApp checkout also accepts `./Cinter run local` directly. No separate setup or initialization is necessary.

Open **http://localhost:20380/**. Edit the existing `layouts/`, `content/`, `Assets/SASS/`, `Assets/JS/`, or `static/` trees directly. Hugo watches the authored source and sends live reload events through the local host. Ctrl-C stops the launcher and its owned services. Stop any older standalone UCReg service or Terminal instance before switching hosts. The launcher binds loopback only and refuses port conflicts; it is not a deployment server.

All local hosts use the same Server-owned Workers account database at `Builds/Applications/UCReg/Cloudflare/Data`. Fresh machines create a unique private bootstrap credential at `Builds/Applications/UCReg/Cloudflare/local-admin.json`; use it only for local login, change the password and remove the file securely. Existing databases and accounts are preserved. Open the global Settings → Account → Federation after ordinary `./Cinter run local`: Steam is available automatically, without an application secret, alternate build, environment variable or flag. Google, Microsoft and Discord become available when their real developer credentials are in the existing private CinterForge provider configuration; Apple and Cloudflare account OAuth use the separately deployed HTTPS development callback relay once it and their provider credentials are configured. The same account is used in native Dev; native federation uses the existing external-browser handoff. First-time verified provider sign-in creates a new member; a linked provider returns to the same account. To add a new service without creating another account, first sign in to the intended account and select Connect in Federation. No email-based merging. Provider-only accounts need no local password and must retain a sign-in method. Ordinary Dev remains Full. Existing account-policy/restricted invocations are retained only for explicit regression diagnostics, not for login or routine development. `./Cinter test local` runs account and gateway tests. Staging means a private application actually deployed on Cloudflare, not a local command. See [Cloudflare staging and local acceptance](readmes/Cloudflare-Staging.md).

| Port | Owner |
|---:|---|
| 20380 | WebApp browser entry, same-origin Python API and live reload |
| 20350 | UCReg API (same service and database) |
| 20340 | Local Converter owner (started/stopped by launcher) |
| 20381 | Internal Hugo development server |
| 20383 | Existing public WebApp runtime adapter |

The launcher discovers installed Hugo via `CINTER_HUGO`, PATH or the native CinterForge Hugo tool on macOS. Dart Sass must be available to Hugo. Live output, caches and resources stay in `Builds/Intermediates/WebApps/Live`. When a verified Builds inventory exists, the runtime uses it; otherwise only existing public catalog metadata is available. Live preview serves Search, Convert and Blockify directly from the sibling CinterForgeConverter web source and starts its owner API. Native conversion requires its existing staged executable. Voxel Assets uses the local owner gallery and shared Builds/Assets. Registry reads Builds/Registry/Output/Upload/Cards.zip (with older layout compatibility), falling back to the published public archive through the same-origin gateway. No legacy website is needed. CodeOSS and Blockbench still use their existing staged products. Browser workspace navigation animates by default. Collection → Settings → General → Animate workspace buttons switches to a fixed row immediately and persists the preference in this browser. `workspaceSwitcherMotion = "animated"` is the authored default. The installed Terminal strip retains its existing native layout. Port 20350 is API-only; page requests redirect to 20380. The raw Hugo port is not the account-enabled browser entry point. Check `/api/live/status` for the current live revision and Code/Blockbench marker availability; if Code is missing, refresh the existing owner outputs with Terminal `./Cinter all dev`. No substitute editor is generated.

The integrated component producer remains `tools/build_integrated_webapps.py` and the portable package builder remains `runtime/package.py`. Keep the release closure and existing build verification intact. Production Worker deployment and Cloudflare database migration are separate from this local development host.


Account license testing: sign in on UCReg → Login as the local administrator, create or select a member, and choose Manage in the Licenses column. Grant or revoke a canonical Pack with a reason. Sign out and sign in as the member to inspect My Packs & Licenses. Restart the service and refresh the account to verify persistence. No Stripe credentials, legacy site build, or Terminal rebuild are required. This tests the server authority and browser administration; native authorization and hosted paid-route enforcement remain separate integration work.

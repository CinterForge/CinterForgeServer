# CinterForgeServer

Public CinterForge Python service and command entrypoint. The Server Python
package is **`cf`**; the user-facing command is **`./Cinter`**.

```bash
./Cinter setup
./Cinter run
./Cinter build cfimage linux Release  # delegates to CinterForgeOS/CFOS
```

The full Server entrypoint is `CinterCore.py`, and Python dependencies are
specified by `requirements.txt`. The managed Python environment is staged in
the **sibling `Builds` directory**, not the source checkout.

`cf/build_cinterforge/` retains Server-owned data, registries, asset preparation,
publishing and Python environment utilities. The macOS/Linux/Windows Creative
Suite application lifecycle, adapters and recipes are **owned by the sibling
`CinterForgeOS/build/creativeSuite/` directory**; they are not duplicated in
this repository. The former package path `cinter/` is retired.

For the OS image, use `CinterForgeOS/CFOS`; for conversion use
`CinterForgeConverter/CC`; for the integrated Hugo WebApp use
`CinterForgeWebApp/Cinter`.

The canonical developer RuntimeEnv producer remains `cf/build_cinterforge/runtime/developer_runtime_bundle.py`, with tests in `cf/build_cinterforge/tests/`. The duplicate producer and superseded IF-maintenance copy of its suite are retired. Generated-tree cleanup is shared through `ServerSDK/Common/Hosting/filesystem.py`; actual macOS lifecycle acceptance of the December 28 recovery change is pending.

## Standard Server lifecycle

```bash
./Cinter setup all
./Cinter build all
./Cinter stage all
./Cinter test all
./Cinter all all publish beta
```

Use `mac`, `win`, `linux` or `all` in the platform position. Explicit standalone Publish is `./Cinter publish <platform> <channel>`. The default lifecycle still produces CinterEnv and RuntimeEnv. To run RuntimeEnv and ServerSDK without CinterEnv, use `./Cinter <setup|build|stage|test> runtimeenv <platform>`, `./Cinter publish runtimeenv <platform> <channel>`, or `./Cinter all runtimeenv <platform> publish <channel>`. This scope skips CinterEnv, includes Endstone and the headless Inform toolchain, independently resolves RuntimeEnv wheels (reusing verified prior wheels when available), shares existing native-library caches, and preserves the other environment entry in the remote manifest. macOS is the maintainer build host. Server-owned portable environment candidates, wheel inventories, Runtime packages, and staging are under sibling `Builds/Applications/CinterForgeServer`. Lifecycle logs are in the native application root under `Logs/CinterForgeServer/Lifecycle`, with stable operation/target filenames replaced per invocation. Shared DevTools remain in `Builds/Toolchains`. The old special targets are retired; delete `cf/runtime/lifecycle.py` if present from prior deliveries.

`all all` runs the Mac lifecycle first, then Linux and Windows, stopping at the first failed target. The `publish <channel>` suffix starts publication only after every requested target passes Test. A missing or incomplete shared IF browser tree or missing/empty third-party web closure fails Build before target Python environment assembly. Mac Setup owns the shared browser tree; Mac Build owns the resulting IF products. Fix the first Mac error rather than creating replacement directories or running foreign Builds. Read the original `all-mac.log` under the native Lifecycle logs before rerunning, since logs are replaced on invocation. Existing verified Python candidates remain reusable when their exact current input and member checks pass.

IF Setup explicitly acquires missing Bocfel WASM through the existing Eidolon producer before consolidating browser libraries. The finished `Builds/InteractiveFiction/Bocfel/Web` package (runtime, notices and producer manifest in its parent) is shared by headless traversal, optional replay and web-tool packaging. Subsequent Setup reuses the existing complete package; an incomplete package fails visibly. JavaScript remains the default gameplay backend.

Mac IF Setup produces Graphviz from the existing maintainer Homebrew native dependency collector and uses the official pinned macOS Inform 10.1.2 prebuilt DMG (Inform 6 6.41), extracts only the headless CLI tools and Internal resources, and verifies the release checksum and native compilation. No third-party Inform source compilation during Setup. Source-built CLI receipts are no longer accepted; Setup replaces the obsolete compiler closure with the official prebuilt. Windows and Linux retain their existing official ZIP and Debian prebuilt acquisition. It does not download the old `cdndev.ucreg.io/interactive-fiction/tools` runtime bundle. The native Graphviz closure includes relocated plugins, redistribution notices, receipt hashes and real SVG/plain/PNG probes. GLib SPDX license files in the installed keg are collected directly; if the keg lacks the primary license, Setup acquires the exact installed formula’s GNOME source archive, verifies its recorded SHA-256, and copies the regular LICENSES members with provenance. Missing or invalid source notices are fatal. Existing verified native tools are reused. Foreign Setup uses retained tools or explicitly configured archives, otherwise directly acquires the existing upstream prerequisites; an explicitly configured download failure is fatal. Compiler identification probes use Inform 6 `-h1` and Inform 7 `-version` and reject failures. Setup also acquires the pinned standalone Inform 6 library 6/11 from IF Archive, verifies its archive SHA-256 and exact members, and retains its original readme and member receipt at `Builds/InteractiveFiction/Tools/Inform/Library/6.11`. The same library is sealed into all RuntimeEnv targets and used explicitly by standalone Inform 6 compilation; project-local PunyInform retains precedence. Verified official prebuilt compilers are not rebuilt to acquire the library. The real compilation/relocated environment Test remains required before Publish.

Environment Test extracts a staged ZIP once into a visible disposable `Intermediates/EnvironmentAcceptance/<platform>-<arch>-<profile>` workspace (Linux on macOS uses guest-native extraction). The relocated file inventory and native probes are still verified. The workspace is removed on success or failure; a forcibly interrupted run can leave only the named workspace, and an existing workspace is an explicit error rather than a new copy. Stop active lifecycle operations before removing an abandoned workspace. Test never retains a full extracted environment. Verified Test receipts remain alongside the staged ZIPs, not in temporary directories. Native audits, last-command logs and Linux failure diagnostics use stable filenames under `Builds/Logs/CinterForgeServer/EnvironmentAcceptance/<platform>/<arch>/<profile>`. Existing Setup wheel caches and Build products are separate and unchanged.

IF story packs and Starter resources follow the same distribution channels as the environment archives. `internal` uses `cdn-assets-dev/CinterForgeServer/Distribution/InteractiveFiction`, `beta` uses `cinterforge/CinterForgeServer/Distribution/beta/InteractiveFiction`, and public `release` uses `cinterforge/CinterForgeServer/Distribution/InteractiveFiction`. Each has `story-packs/` and `resources/` children. The normal Server Publish selects exactly its requested channel; `dryrun` performs no IF uploads. Setup preserves available local projects and bundles first; when restoration is needed it uses the explicit lifecycle Publish channel, `CINTERFORGE_IF_CHANNEL` for standalone Setup, or defaults to internal with maintainer credentials and release without them. Public distribution must have the necessary rights for the story and resource contents. Existing legacy R2 objects are not deleted.


The current implementation is partial: Setup acquires pinned interpreter archives and resolves platform-specific Python wheelhouses using the target interpreter. Build now installs the exact Setup wheel inventories offline into the target portable Python interpreters, and Stage copies and verifies those Python-only candidates. Linux candidates include the verified Cairo native closure and a generated executable `python/bin/cinter-python` (inside either environment ZIP), which resolves the installed root and supplies the bundled native loader path. Use that entrypoint with Python arguments or `-m`, not the build-time console-script shebangs. The existing Stage Test exercises that same launcher. Other native dependencies, console-script relocation, macOS/Windows native library provisioning and full environment assembly remain incomplete. Build/Stage also create the shared Endstone display candidate; incomplete phases return nonzero. Test and Publish are blocked until the actual target environments and acceptance exist. For the current Linux candidate checkpoint, invoke `./Cinter setup linux`, `./Cinter build linux`, `./Cinter stage linux`, and `./Cinter test linux` separately: the deliberate incomplete-environment exit status prevents the aggregate `all` workflow from reaching later phases. Stop if a phase fails for any other reason; no publication is authorized by a candidate check. See [deployment instructions](cf/runtime/DEPLOY.md) for standalone display prerequisites. The legacy developer virtual environment still uses its previous paths; moving that provisioning and its consumers remains outstanding. Existing working environments are not relocated in place.

See [RuntimeArchitecture.md](RuntimeArchitecture.md) for the capability matrix, six-bundle chart, Creative Suite ownership, SVG and deployment architecture. See [ServerProject.md](ServerProject.md) for current status and the next task. The Creative Suite remains under CinterForgeOS; its separately built native applications consume appropriate Server environment artifacts later.


Foreign-platform Setup consumes the independent Terminal-owned DevTools product from `Builds/Toolchains`. If missing, it downloads the verified standalone beta SDK; it never invokes its producer. Publish DevTools independently from the Terminal repository with `./Cinter all devtools publish beta`. The existing sibling Terminal source is still used for shared runner/portable-Python code, not for installing or building Terminal.

### macOS native Cairo checkpoint (Drop 22)

Mac ARM64 Setup now acquires Cairo from the existing Server maintainer Homebrew installation (installs the Cairo formula if absent), records the local keg versions and source hashes, collects redistribution notices, and copies the non-system ARM64 dylib closure into the existing Mac environment intermediate directory. Copied load commands use `@loader_path` and the copied libraries are ad-hoc signed. No Homebrew dependency is introduced on consumer machines. Build installs the same exact Setup wheelhouse, includes this receipted closure and generates `python/bin/cinter-python` in both Mac archives. Stage verifies the native file inventory and launcher; Test invokes the relocated pinned interpreter, renders SVG pixels and checks dyld's actual loaded image paths. Native Mac execution is not yet verified. Unresolved Mach-O references or missing notices fail closed. Font resources, other native/executable dependencies, service closure, release signing and actual publication are not completed by this checkpoint.

The Linux producer is running on HOPE-DEV under Drop 20. Do not replace its producer source until Linux Build, Stage and Test have finished: the current archive verifier fingerprints the producer file. While Linux runs, `./Cinter setup mac` on the existing source can acquire Mac wheel candidates independently without using the AMD64 VM. After Linux completes, apply Drop 22 and run Mac Setup again; the verified wheel receipt is reused if unchanged. Run Mac Build, Stage, Test individually, advancing only on the known deliberate incomplete-environment guard. Do not run aggregate Publish until full target closure and acceptance are implemented.

### RuntimeEnv dialogue and Glulxe release review

Server Setup acquires RiveScript JS 2.2.1 (npm registry SHA-512 integrity) and the Standard Brain from the exact release source commit (`gitHead`), retaining both MIT license files and a member-hash receipt under `Builds/InteractiveFiction/Dialogue`. A.L.I.C.E. is not packaged. Build seals these files in RuntimeEnv; Test executes the actual prebuilt using existing MiniRacer, tests upstream player-name dialogue plus a single authored `smoke.rive` character, and requires isolated player state before issuing a RuntimeEnv receipt. No new service, Node installation or character schema is required.

Publishing the selected Glulxe runtime requires an explicit release-owner review before Setup begins. After reviewing the embedded dependency licensing and notices, answer the interactive preflight once. Approval is saved in `Builds/Applications/CinterForgeServer/Approvals/Glulxe.json` and reused across future publishes (including unattended runs and other targets). It is scoped to the exact pinned archive, version and distributed member hashes; changed pins or a missing/invalid receipt require renewed approval. Delete the receipt to revoke saved approval. For independent CI workspaces, `CINTERFORGE_GLULXE_LICENSE_REVIEW=emglken-0.7.2-672a65fb2c6cb039` remains an explicit invocation-only acknowledgement. Unapproved noninteractive publication fails before Setup rather than waiting for input. This acknowledgement is not a substitute for license compliance. Local Setup/Build/Stage/Test and dry-run publication do not require publication approval.

## ServerSDK

See [ServerSDK](ServerSDK/README.md). Normal `build`, `stage`, `test` and explicit `publish` include the platform-neutral ServerSDK, including `./Cinter all runtimeenv all publish beta`. SDK-only Build/Stage remain optional shortcuts. Consumer Setup reuses the owner RuntimeEnv preparation boundary for stale Build/Stage/Test closures; it preserves current accepted bytes, stages a valid new Build, executes only the affected existing environment acceptance, or invokes the existing scoped producer if no verified current artifact survives. Never create a passing receipt without actual target execution. Publish verifies the staged SDK and distributes one shared ZIP in the selected channel under `CinterForgeServer/Distribution/[beta/]ServerSDK/`.

## Desktop HTTP listener contract

`CinterCore.py` starts the existing CinterHTTP listener on IPv4 loopback (default
20380), waits for the actual socket bind before reporting readiness, and closes
the aiohttp runner on shutdown. The optional legacy progress/files helpers use
the same managed lifecycle. The desktop HTTP middleware rejects foreign Host,
Origin, Referer and cross-origin browser requests; it no longer grants wildcard
CORS. Serve the desktop WebApp and its direct API calls from the same origin.
The separate Runtime Preview on 20383 is not changed.

Managed native mode is selected explicitly with `--native-session`. The parent
must provide a fresh 36-byte URL-safe random credential (48 ASCII characters)
followed by a newline on its private stdin pipe. Missing or malformed input
fails startup; the credential is never placed in argv, saved CinterSession
settings or logs. All routes, including static files and optional auxiliary
listeners when started with that credential, require exactly one matching
`X-CPH-Token` header in addition to the existing loopback/Origin policy.
The middleware consumes that header before dispatch so legacy route handlers
and the embedded IFPlayer adapter cannot log or forward the credential.
Standalone invocation without that flag retains the existing local-only
behavior for development. The native owner must launch in managed mode and
forward requests server-side with a separate process credential, not expose it
to WebView JavaScript or use the LAN session token. Native launcher, routing,
Collection ownership and hosted account authorization still need integration.
Do not expose this listener to a remote network or treat a local caller as an
authenticated CinterForge account. Optional AI catalog diagnostics remain
separate from socket readiness.

### Managed desktop process ownership

The launcher's private stdin pipe must stay open after the token line.
CinterCore reads the token without buffering, then watches that pipe for EOF.
Closing the write end (including launcher process exit) requests normal HTTP
and worker shutdown. Additional bytes are a protocol error. After successful
listener bind, managed mode emits the exact private stdout line
`CINTER_NATIVE_READY http://127.0.0.1:20380/` (using the actual configured port).
The line contains no credential and is not account or feature readiness.
Terminal must still supply the actual packaged Server interpreter/entrypoint,
retain the pipe, monitor process exit, and forward authorized requests.

Legacy AI generation, bot commands and the unfinished Suite routes load their
existing owners on invocation instead of imposing their dependencies on HTTP
startup. Missing command dependencies report the actual error. Discord OAuth
identity federation and existing communications remain shipping requirements;
they are not replaced by this transport contract.

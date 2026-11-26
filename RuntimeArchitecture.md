# CinterForge Runtime and environment architecture

**Architecture contract — 2026-11-26 (engineering delivery 17).** The tables and diagrams describe the required end state, not a claim that all capabilities have been implemented. See [ServerProject.md](ServerProject.md) for the continuation ledger, evidence and current gates.

## Drop 16 — superseding product dependency acquisition contract

The source-clone fallback diagrams and prose below are historical, not the current contract. Each product repository publishes its own accepted platform outputs to Cloudflare. A consumer uses an existing local sibling source checkout unchanged, invoking its owner Setup and dirty-gated Build when necessary; if absent, Setup downloads and verifies the published artifact at the same canonical shared Builds output path. No managed product clone or pull; no compiler or network fallback in Build. DevTools remains independently published and download-only for consumers. CraftMaster's `cinterforge-leveldb` is an explicit source-library exception: CraftMaster Setup clones the maintained fork only if absent, using its default branch, verifies CMake and headers and preserves existing local edits. Offline guest Setup and Build must never clone. Terminal delegates the exception to local CraftMaster; a downloaded CraftMaster Stage needs no LevelDB source.

```mermaid
flowchart TD
  S[Consumer Setup] --> Q{Local product sibling?}
  Q -->|Yes| L[Owner Setup and dirty-gated Build]
  Q -->|No| P[Download verified owner platform artifact]
  L --> B[Canonical shared Builds output]
  P --> B
  B --> C[Consumer Build and Stage]
```

Implemented first handoff: CraftMaster publishes the existing Mac/Linux/Windows distribution ZIPs, requiring matching native and incremental acceptance receipts for every target selected; Terminal restores the exact verified ZIP Stage to `Builds/CinterForgeCraftMaster/Stage/<platform>`, including owner-authored Python runtime and world installer. Terminal Setup downloads through the existing public beta/release channel, beta by default (`CINTER_CRAFTMASTER_DISTRIBUTION_CHANNEL`); Build validates and reuses Stage without invoking owner compilation. Missing local Server/Code/Voxel product sources now fail clearly rather than falling back to managed clones; their owner publication/consumer restore paths remain unfinished. Server still has native environment and transitional source dependencies, and intentionally cannot publish incomplete environments. No actual cross-platform native acceptance or live R2 publication has been performed in this drop. See the ledger for clean-machine evidence and current gates.

## Ownership and deployment

CinterForgeServer owns the shared, independently deployable CinterForge Runtime, including the Endstone adapter. CinterForge Runtime does not require the full Server application, Terminal, WebApp, authoring environment, or a development VM on the deployment host. Standalone Endstone is the first Minecraft runtime acceptance host, then CraftMaster integrates conversion, Atlas, packs and Java/Bedrock hosting; Cloud and Terminal are parallel downstream deployment targets. WebApp retains browser-native execution and UI; Converter owns general conversion; Plugins owns Registry, providers, Pack production and contributions; OS owns the application environment and native Creative Suite lifecycle; Hope owns architecture and engineering contracts. Do not resurrect a monolith.

```mermaid
flowchart TD
  T[Terminal] --> R[Server-owned CinterForge Runtime]
  W[WebApp / browser adapter] --> R
  O[CinterForge OS] --> R
  CS[Creative Suite applications] --> O
  G[Plugins and Packs] --> CS
  E[Endstone / Bedrock adapter] --> R
  R --> K[Card I/O and UCI]
  R --> C[Collection and Binder services]
  R --> I[Interactive Fiction / world state]
  R --> D[PDF and SVG services]
  R --> P[Plugin resolution and content deployment]
  A[CraftMaster / Atlas] --> K
  V[Converter] --> K
  F[Forge] --> K
  G[Plugins and Packs] --> P
```

Arrows show capability consumption, not a requirement for browser code to import Python or Runtime to read sibling repositories on an installed machine. The browser counterpart uses the same data contracts; preserve offline browser execution.

## Creative Suite — retained, later integration

The Creative Suite remains part of the platform architecture. CinterForgeOS owns native application recipes, upstream application baselines, maintained branded forks, packaging and installed-product acceptance through its existing `./CFOS` lifecycle and `build/creativeSuite/` (including the `input/Creative Suite.csv` catalog documented in Hope). Plugins owns product and Pack Cards, templates, install definitions and contributions; WebApp owns application discovery and browser integration. Server supplies versioned CinterEnv and RuntimeEnv bundles from Builds. The Suite consumes the appropriate environment when needed; native applications and their own libraries are separately deployable products, not contents of either environment bundle.

```mermaid
flowchart LR
  S[Server: standard lifecycle] --> B[Builds: six environment bundles]
  B --> O[OS: existing CFOS lifecycle]
  P[Plugins: product Cards / Packs / templates] --> O
  O --> U[Upstream app baselines]
  O --> F[Maintained Creative Suite forks]
  U --> T[Native installed acceptance]
  F --> T
  W[WebApp / launcher] --> F
```

Do not delete suite applications, recipes, installers, baselines or integration capabilities merely because their implementation is deferred. Request the current CinterForgeOS repository at that milestone, read actual source and preserve working applications. Ownership follows Hope's Repository Architecture, OS System Architecture and Coding Rules. The OS source has not been supplied yet. No new Server-to-OS build dependency is introduced in this delivery.

## Capability profiles

CinterEnv is a superset of RuntimeEnv. The two use the same shared implementations and compatible dependency versions within a platform, not two parallel stacks. The capability list is a target; exact Python and native dependency locks must be derived from real source and validated in each target environment.

| Capability | CinterEnv | RuntimeEnv |
|---|:---:|:---:|
| Python and required JavaScript execution | Yes | Yes |
| Card I/O, UCI, JPEG payload | Yes | Yes |
| Collections, Binders, inventory | Yes | Yes |
| PDF books, links and SVG rendering | Yes | Yes |
| Interactive Fiction execution and save state | Yes | Yes |
| Plugin catalog/resolution and published-content execution | Yes | Yes |
| Authorized content deployment, world state and commands | Yes | Yes |
| Forge authoring and SVG properties editing | Yes | No |
| AI inference and generation | Yes | No |
| RAG, embeddings, image generation | Yes | No |
| PSD import | Yes | No |
| Converter, asset conversion and Blockify | Yes | No |
| CraftMaster world conversion and Atlas authoring | Yes | No |
| IF Editor and development/build tools | Yes | No |
| Native Creative Suite applications | Separate OS-owned products; consume as needed | Separate OS-owned products; consume as needed |

RuntimeEnv includes only the dependencies necessary to execute published content. No AI models, GPU/toolchain libraries or authoring dependencies by default. A provider-backed plugin can expose an optional capability, but a missing capability must be explicit; do not silently install CinterEnv on a Runtime host. JavaScript execution does not imply a browser on every host.

```mermaid
flowchart TB
  subgraph CE[CinterEnv - full environment]
    A[Forge / SVG authoring]
    B[AI / RAG / generation]
    C[Converter / CraftMaster / IF editor]
    D[Build and development tooling]
    subgraph RE[RuntimeEnv - minimal shared execution closure]
      K[Cards / UCI / Collection / Binders]
      I[IF / world state / command dispatch]
      S[PDF / SVG / image rendering]
      P[Runtime plugins / content deployment]
    end
  end
  RE --> E[Independent Endstone provider]
  RE --> T[Terminal]
  RE --> O[OS / Creative Suite]
  CE --> O
  RE --> R[Hosted Server]
```

## Six deployment bundles from macOS

The Mac is the maintainer build environment for all targets. Initial architectures match the existing Terminal release matrix in `host/lifecycle/universal_package.py`: macOS ARM64, Linux x64 and Windows x64. Additional architecture variants require a separate verified target decision. The 68K Terminal does not run these Python environments.

| Platform / architecture | Authoring bundle | Execution bundle | Target-specific closure |
|---|---|---|---|
| macOS ARM64 | CinterEnv | RuntimeEnv | Mach-O executables, ARM64 wheels, dylibs and compatible signing/loader paths; MPS/CPU authoring dependencies |
| Windows x64 | CinterEnv | RuntimeEnv | PE executables, win_amd64 wheels, DLLs, applicable C runtime; optional authoring CUDA/DirectML capabilities as supported |
| Linux x64 | CinterEnv | RuntimeEnv | ELF executables, compatible Linux wheels, shared libraries, glibc baseline, declared CPU/GPU authoring capability |

All six are independent, versioned, relocatable deployment artifacts produced under sibling `Builds`. The two profiles share the existing verified interpreter archive per target but must not share mutable installed site-packages. The exact final artifact names/layout are to be finalized in the producer, using existing central Builds conventions. Never ZIP a host developer venv or use macOS wheels/libraries in a Linux/Windows package. Do not use pip's host marker evaluation to pretend that foreign native dependencies were resolved. The existing portable Python archive cache remains the canonical acquisition source.

```mermaid
flowchart TD
  M[macOS maintainer build] --> S[Setup: shared verified sources and target tooling]
  S --> MA[macOS ARM64 native runner]
  S --> L[Managed Linux x64 runner]
  S --> W[Managed Windows x64 runner]
  MA --> MC[CinterEnv macOS]
  MA --> MR[RuntimeEnv macOS]
  L --> LC[CinterEnv Linux]
  L --> LR[RuntimeEnv Linux]
  W --> WC[CinterEnv Windows]
  W --> WR[RuntimeEnv Windows]
  MC --> B[Builds: six versioned bundles]
  MR --> B
  LC --> B
  LR --> B
  WC --> B
  WR --> B
  B --> ST[Stage: sealed manifests and artifacts]
  ST --> TE[Test: real target execution and relocation]
  TE --> PU[Publish: explicitly authorized channel]
```

Setup acquires pinned interpreters, target-native wheels/libraries and source inputs through existing managed Toolchains/VM infrastructure. Build assembles from Setup-provisioned inputs offline; Stage seals and verifies the exact manifests; Test separately exercises actual relocated software, native library loading, relevant application flows and Endstone hosting; Publish uploads only accepted artifacts. Do not add lifecycle tests to Setup/Build/Stage. Source and native packages have version/provenance and SHA-256 records; preserve file modes, library closure and platform ABI. No private paths or unlicensed redistributions. A bundle must not require the source checkout, the maintainer's home directory, a system-wide development venv or untracked dependencies at runtime.

**Endstone distinction:** a Linux/Windows provider may supply its own BDS, Endstone embedded Python and compatible MediaPlayer. The portable RuntimeEnv bundle must support the compatible host interpreter and include/declare the necessary plugin dependency closure, not replace its interpreter blindly. The Mac RuntimeEnv is useful for native applications; it is not a claim that native macOS BDS/Endstone is supported. The existing Mac integration hosts compatible Linux BDS. No entire CinterEnv, developer VM, Rust or separate renderer toolchain is required at an Endstone host. Provider restrictions, Python ABI, native library loading and actual display interaction require acceptance.

```mermaid
flowchart TD
  AT[Terminal / Atlas / Forge / IF authoring] --> PUB[Published world, story and portable Cards / PDFs]
  RE[RuntimeEnv and CinterForge Runtime] --> H[Compatible provider: BDS + Endstone + MediaPlayer]
  PUB --> H
  H --> CL[Normal Bedrock client and required resource / behavior packs]
```

## Canonical SVG architecture

SVG is the canonical authoring template and compositing document, including plugin templates. PSD is optional Converter import only. Remove the legacy PSD-derived JSON scene renderer when its native SVG replacement is delivered; do not maintain two canonical rendering engines. The old import/export intermediary may remain an implementation detail of PSD import, not the native Forge scene model. The Properties panel reads and edits the SVG DOM: IDs, hierarchy, transforms, text/tspan, image sources, style, dimensions, control/metadata bindings and template-defined editable properties. Preserve established control semantics and Card export; keep the compositor as a thin load/bind/edit/serialize/render/export service. Do not invent a second binding schema without inspecting actual existing controls. Browser rendering uses native SVG; Python uses the existing CairoSVG stack for headless rasterization. No Rust. Bedrock scripting has no DOM/Canvas/SVG renderer; send the raster buffer to the existing Endstone/MediaPlayer display path and retain interactive link/element hit targets separately. Never imply arbitrary external URLs can launch on a remote stock client.

```mermaid
flowchart TD
  P[Optional PSD import] --> SVG[Canonical SVG document]
  A[Native SVG authoring / plugin template] --> SVG
  SVG <--> PR[Properties: inspect and edit SVG DOM]
  SVG --> BR[WebApp / WebView: native SVG rendering]
  SVG --> PY[Python: existing SVG-to-raster stack]
  PY --> BE[Bedrock: existing display and input adapter]
  BR --> J[CinterForge JPEG Card export]
  PY --> J
```

The JPEG Card container, canonical UCI, v2/v3 payload compatibility, metadata and original embedded asset bytes do not change. Preserve actual Card faces when rendering binders. PDF is the sole new book authoring format; retain original document, link annotations and click geometry. Java uses native item representations with persistent references; CraftMaster converts and preserves those references. Both IF and Bedrock consume the same published Books, Cards and Binders. Collection import/export must retain the exact original JPEG bytes and distinguish personal from world-owned content. Village bounds govern the scope of all spatially indexed contents.

## Current source and constraints

| Source | Evidence / task |
|---|---|
| Server `requirements.txt` and `cf/build_cinterforge/setup_cinterforge.sh` | Existing full CinterEnv venv and platform-marked requirements; currently not a fully locked portable bundle. Preserve existing dev environment. |
| Terminal `host/python/portable_python.py` | Existing pinned CPython 3.11.18 producer; shared archive acquisition and read-only spec API added in delivery 03. No new toolchain. |
| Terminal `host/lifecycle/universal_package.py`, `bootstrap_bundle.py` | Existing release targets and managed runner contracts. Reuse, rather than duplicate or start new unmanaged VMs. |
| Server `cf/runtime/pyproject.toml` | Current Endstone deployment candidate pins Pillow 11.3.0 and SDK 0.1.0. |
| Server `requirements.txt` | Full environment pins Pillow 10.4.0, CairoSVG 2.7.1 and mini-racer 0.14.1; Pillow mismatch with candidate needs actual compatibility resolution. PDF extraction dependency `pypdf` currently unpinned; a real PDF rasterizer dependency needs verification, not assumption. |
| Plugins `pipeline/build/assets/generate_build_assets.py` | Existing `cairosvg.svg2png` path. CairoSVG also needs platform-specific native Cairo libraries; verify the actual closure on all targets. |
| Server `cf/imaging/cinter_psd.py`, `json_to_svg.py`, `export_assistant_svgs.py` | Existing PSD import/export and SVG converter, not yet a native SVG Forge pipeline. |
| WebApp `static/Code/Cinter/Render/CinterCompositor.js`, `static/Code/Workspaces/Forge/Forge.js` | Existing compositor and Forge property/binding integration to replace directly with SVG DOM. |
| Plugins `_EMPTY Templates/CARD-EMPTY.svg` | Existing authored SVG example. |

## Existing Server lifecycle (delivery 05)

From the Server checkout, with the current Terminal sibling containing the shared interpreter producer:

```bash
./Cinter setup all
./Cinter build all
./Cinter stage all
./Cinter test all
./Cinter all all publish beta
```

Replace `all` in the platform position with `mac`, `win`, or `linux` for individual targets. The existing explicit Publish phase is available as `./Cinter publish <platform> <channel>`. No application argument, special Runtime/environment target, new lifecycle script or parallel dispatcher. Each platform produces both profiles. Existing unrelated application delegation is preserved until the owning OS integration is addressed.

The former special targets `runtime` and `environment-bases` are retired. Their useful code lives in the existing `cf/build_cinterforge/runtime/developer_runtime_bundle.py`, invoked by the existing dispatchers. Delete the redundant `cf/runtime/lifecycle.py` from previous deliveries; retain the actual plugin, deployment preparation and pack sources. Setup now acquires the selected pinned interpreter archives and resolves target-native Python wheels using the existing managed AMD64 backend for Linux and Windows, and the native interpreter for macOS. The RuntimeEnv wheelhouse is derived offline from the full CinterEnv wheelhouse, with byte-identical shared wheels. This is a Python dependency acquisition step, not a complete environment: Cairo/native libraries, the Endstone Pillow pin reconciliation, and additional Runtime closure are still outstanding. Acquisition receipts and wheels are generated under `Builds/Intermediates/CinterForgeRuntime/Environments/<platform>/<arch>`. The new path has not yet been executed on the Mac maintainer host. Build and Stage produce/verify the shared Endstone display candidate only. All three return nonzero while full dependency provisioning and bundle assembly are incomplete. Test and Publish fail closed; no acceptance receipt or remote upload is issued. No full six-bundle release has been produced. Next: verify actual target-native wheel resolution, finish native library provisioning and environment assembly in the same files, then native Test and existing Publish integration. See ServerProject.md for exact results.


## Independent DevTools product (delivery 06)

The DevTools SDK belongs to the Terminal repository but is not a Terminal application artifact. The SDK producer has no dependency on a built CinterForge application, CinterEnv, RuntimeEnv, or another product repository. Xcode/macOS and upstream pinned tool dependencies are the bootstrap prerequisites. The published SDK is consumed by other products: Setup reuses compatible `Builds/Toolchains`, otherwise downloads and verifies the standalone published package. It must not build DevTools in a consumer lifecycle.

```mermaid
flowchart TD
  U[macOS / Xcode and pinned upstream tools] --> D[Terminal repo: all devtools publish channel]
  D --> P[Independent DevTools ZIP and manifest]
  P --> T[Terminal Setup]
  P --> S[Server Setup]
  P --> O[Other repo Setup consumers]
  T --> A[Terminal apps: macOS / Windows / Linux / 68K]
  S --> E[Six CinterEnv and RuntimeEnv bundles]
  E --> C[CinterForgeOS and Creative Suite]
```

Use the existing `./Cinter all devtools publish <channel>` lifecycle in Terminal. Terminal `all all` excludes DevTools Build and Publish; it only consumes the SDK during Setup. Keep the existing canonical ZIP filename, `devtools-artifacts.json` scoped publication, `Builds/Toolchains`, pinned ABI checks and managed guest. The Server lifecycle and six-bundle architecture remain unchanged. Server still imports existing shared runner code from the Terminal checkout at build time; it does not require Terminal installed or running. Remaining repositories must adopt the same prerequisite contract when integrated. Native clean-host DevTools and consumer acceptance remain pending.


## Dependency graph and lifecycle ownership (current contract, delivery 11)

Arrows indicate producer → consumer. This supersedes the earlier Terminal-first implementation sequence. DevTools is an independent build-time input; it is not included in the deployed hosting container.

```mermaid
flowchart TD
  D[Independent published DevTools] --> T[Shared Builds/Toolchains]
  T --> S[Server: CinterEnv and RuntimeEnv]
  S --> E[Standalone CinterForge Endstone plugin]
  E --> C[CraftMaster: conversion, Atlas, packs and hosting]
  T --> C
  C --> H[Cloud: CraftMaster Linux container]
  C --> A[Terminal application]
  T --> K[Code]
  T --> V[Voxel]
  K --> A
  V --> A
  S --> A
  A --> I[Complete Terminal application: Stage, Test, Publish]
  S --> O[CinterForgeOS]
  O --> Q[Creative Suite]
```

| Terminal dependency | Source policy |
|---|---|
| DevTools | Reuse compatible `Builds/Toolchains` or download verified published SDK. Never build as a consumer. |
| CinterForgeServer | `main` |
| CraftMaster | `main` |
| CinterForgeCode | `cinterforge/cinterforge` |
| CinterForgeVoxel | `cinterforge/cinterforge` |

Terminal Setup first uses a valid sibling checkout when present, without pulling, resetting or switching it. Only missing siblings are cloned or fast-forwarded on the configured branch under `Builds/CinterForgeTerminal/Dependencies/Sources`. Setup invokes the owning Setup with the appropriate target. Local sibling checkouts are authoritative even with uncommitted edits or a different branch. Keep local changes safe and reject dirty/diverged managed source instead of resetting it. Build checks the entire selected source tree using a cheap metadata snapshot of tracked and nonignored untracked files (path, modification time, size, change time and mode), plus Git HEAD where present. No source-file byte hashing or trial compilation to determine dirtiness. A missing or changed snapshot or missing/invalid build outputs triggers the owning Build; that owner decides what incremental compilation is needed. Unchanged snapshots with valid outputs skip the owning Build. Build embeds the dependency closure before final Terminal packaging; the existing output integrity checks are retained. Terminal Stage stages only the final integrated application. Test exercises that application. Publish distributes it, not DevTools. No new public lifecycle calls or separate dependency scripts. Resolve each owner's existing internal dependency closure (including CraftMaster's maintained LevelDB source) through that owner. No circular dependency: Server can use the shared build-time DevTools and existing build-helper implementation but must not require a built Terminal application. CraftMaster and its existing LevelDB input now implement this selection and metadata gate; native acceptance is pending. Server now honors the shared Builds root in a nested checkout. Server owner-bundle integration remains pending. Code and Voxel acquisition and compilation now select the maintained forks through the existing Terminal integration adapters; native end-to-end verification remains pending.

## Server output ownership and bundle candidates (delivery 07)

```mermaid
flowchart TD
  P[Existing Setup: pinned Python and exact wheel inventories] --> B[Existing Build: install offline]
  B --> R[Builds/CinterForgeServer/Environments]
  R --> M[mac/arm64: CinterEnv.zip and RuntimeEnv.zip]
  R --> W[win/x64: CinterEnv.zip and RuntimeEnv.zip]
  R --> L[linux/x64: CinterEnv.zip and RuntimeEnv.zip]
  M --> G[Stage verified archives]
  W --> G
  L --> G
  G --> X[Native Test: full environment and application acceptance]
  X --> U[Publish only after PASS]
```

Server-owned new environment wheelhouses and acquisition logs are under `Builds/CinterForgeServer/Intermediates/Environments/<platform>/<arch>`. Build candidates are under `Builds/CinterForgeServer/Environments/<platform>/<arch>`, Stage under `Builds/CinterForgeServer/Staged/0.1.0/Environments/<platform>/<arch>`, shared Runtime candidate in the Server root, lifecycle logs in its `Logs` directory. The existing shared interpreter archive cache and `Builds/Toolchains` remain shared. Older Server developer venv/output consumers still need migration; do not move an existing venv with absolute-path launchers. The Python-only archives are not complete deployable environments: native library closure (including Cairo), portable entrypoints, full runtime capabilities, native acceptance, and Publish remain outstanding. The Pillow pin is now aligned to 11.3.0.

Routine CraftMaster Test no longer creates a new TestGrounds world. It retains its real atest and incremental conversion acceptance; full generation/hosting/conversion is explicit through `./Cinter test mac "CinterForge TestGrounds"`. Terminal still hosts the existing verified published fixture. No new lifecycle target.


## Dependency source selection and incremental builds (delivery 08)

```mermaid
flowchart TD
  D[Published DevTools] --> T[Builds/Toolchains]
  S[Terminal Setup] --> Q{Sibling checkout exists?}
  Q -->|Yes| L[Use local source as-is]
  Q -->|No| M[Clone or pull managed branch in Terminal Builds]
  L --> P[Owner Setup]
  M --> P
  T --> P
  P --> B[Terminal Build: source metadata snapshot]
  B --> C{Unchanged source and valid outputs?}
  C -->|Yes| R[Reuse owner outputs]
  C -->|No| O[Invoke owner Build and internal Stage if needed]
  O --> I[Integrate dependency outputs into Terminal]
  R --> I
  I --> A[Final Terminal Stage, Test, Publish]
```

The same policy applies to Server, CraftMaster, Code and Voxel. Managed branches: Server and CraftMaster `main`; Code and Voxel `cinterforge/cinterforge`. DevTools is a published prerequisite and is never cloned/built by consumer Setup. The independently built Creative Suite remains OS-owned. All source acquisition happens in Setup; Build never fetches or modifies local developer checkouts. A nonignored new file, deletion, rename or timestamp change invalidates the local source snapshot; ignored generated state does not. Record only a successful owner build and validated outputs. Missing output requires rebuilding, even if source is unchanged. Source metadata is a cheap dirty gate, not a cryptographic integrity proof; keep the existing artifact validation.

Implemented here: CraftMaster/LevelDB selection and dirty reuse, shared Builds-root resolution for nested Server, and execution of relocated staged Server Python candidates in Test. The remaining three Terminal owner integrations and native dependencies (including Cairo) are incomplete. No native acceptance receipt or publication is issued for incomplete Server bundles.

### Maintained browser application fork integration (Drop 09)

- Setup selects complete sibling Code/Voxel repositories unchanged, otherwise acquires the maintained `cinterforge/cinterforge` branch under Terminal's managed Sources. Server and CraftMaster remain on `main`.
- Code uses the fork's `.nvmrc`, packageManager and pnpm lock/workspace files. Setup installs the dependency closure into a disposable Builds worktree. Build uses the fork's `build/next/index.ts` server-web target and its existing Gulp browser-extension tasks. The existing static workbench adapter remains the integration boundary, not a separate editor. Browser patches are applied only to the disposable worktree; the local sibling remains untouched.
- Voxel uses the fork's npm lock and `npm run build-web`, through the existing Server browser compilation adapter and WebApp bridge. Setup acquisition and Build compilation are separate; changes to local source files are included. Both browser products retain their existing integration/output locations for compatibility (`Builds/InteractiveFiction/CodeOSS/Web` and `Builds/CinterForgeTerminal/Dependencies/Voxel/Web`). The managed source checkouts are in the Terminal Builds area; no generated source-repo state.
- Build receipts bind the selected source metadata and actual browser output. Setup receipts track package installation inputs separately. Source changes do not by themselves invalidate Setup; a dirty compilation may need an offline reinstall in its disposable snapshot. The offline resolution contract does not yet prove that every fork postinstall script is network-free. Native Mac build/Stage/browser Test remain release gates. No claim of full Server environment or Terminal Server dependency integration.


## CraftMaster hosted-world container target (Drop 10 — planned deployment, first prerequisite implemented)

CraftMaster owns an additional provider-independent Linux x86-64 hosting deployment target, composed from the already owned native CraftMaster Linux build, Server Linux RuntimeEnv, the independently deployable CinterForge runtime and its hosting services. It is not a new product or a second converter. It is not the Terminal desktop build or the DevTools VM. The desired explicit lifecycle is `./Cinter all container publish <channel>` in CraftMaster, using the existing Setup/Build/Stage/Test/Publish driver. This selector is **not implemented yet**. Initially keep it explicit so routine desktop and converter builds do not provision or test a cloud image. The user requested the additional target; this initial selection name and opt-in scope are proposed until accepted.

```mermaid
flowchart TD
  D[Published DevTools — build host only] --> C[CraftMaster Linux x64 native build]
  D --> S[Server Linux x64 RuntimeEnv and services]
  S --> R[Standalone CinterForge runtime / Endstone plugin]
  C --> I[CraftMaster container assembly]
  S --> I
  R --> I
  J[Pinned official Java and BDS acquisition / Endstone / MediaPlayer] --> I
  I --> T[Stage and real Linux container acceptance]
  T --> A[R2 immutable image artifact and verified channel manifest]
  W[R2 published world revision] --> O[Server hosting control plane]
  A --> O
  O --> V[Provider adapter: create / start / stop / delete]
  V --> H[Low-cost x64 Linux VPS with Docker and public UDP/TCP]
  H --> P[One isolated world data volume per customer]
  P --> B[Private R2 verified snapshots]
  B --> O
```

### Contents and lifecycle ownership

| Phase | Container target responsibility |
|---|---|
| Setup | Select sibling owner sources or managed checkouts using the same branch and dirty policy; acquire compatible published DevTools when required, pinned Linux base image and authorized dependencies. No desktop Terminal dependency. |
| Build | Reuse valid owner Linux artifacts or invoke their existing Build when dirty. Assemble a single portable amd64 image from CraftMaster, Server runtime/service code, RuntimeEnv, Endstone/MediaPlayer and supported Java and Bedrock launchers. No AI or authoring stack, Creative Suite, DevTools, compiler or credentials in the deployed image. No world baked into the image. |
| Stage | Seal the image and metadata in CraftMaster's existing Builds ownership. Preserve the immutable image ID, platform, exact owner input hashes and dependency versions. |
| Test | On actual Linux amd64, load/run the staged image, install the selected fixture into an isolated persistent volume, launch real Java and Bedrock independently, verify protocol readiness and clean shutdown, verify actual Endstone plugin and display interaction, validate converter/maps, save/restore/restart, and isolation. Use the small existing fixture; do not generate a large world for every ordinary build. Measure peak RSS, tick timing and disk use. No fake receipt. |
| Publish | Export a portable Docker-loadable image archive, record image ID, archive bytes/SHA-256 and tested dependency versions, upload through the existing CraftMaster R2 transport, verify read-back and publish the channel pointer last. Keep container manifest separate from existing native artifact/world manifests so publishing one does not invalidate another. Proposed location: under the existing channel Distribution prefix, in a dedicated Container subtree. No provider-specific image rebuild. |

Official Minecraft BDS and Java server binaries may be redistributed only when the applicable terms permit it; otherwise retain the existing official, version-pinned acquisition path at deployment after explicit EULA consent. Do not silently accept an EULA or publish Mojang binaries just because they are in an upstream image. Endstone and MediaPlayer use their existing compatible versions and SDK; do not substitute the bundled portable Python for Endstone's embedded ABI. Full Server runtime service packaging and native Cairo closure still need to be completed. Initial display-only plugin cannot be described as delivering maps, IF, Books, Cards or Binders yet.

### Deployment and persistence

The management control plane belongs to Server and delegates provider operations through a thin adapter. Start with one verified Linux VPS provider; add others through the same operations, not duplicated runtime images. Deployment supports an existing Linux Docker host as well as provider-created instances. Initial resource target is Linux amd64, 2 vCPU and 4 GiB memory, with persistent disk and public UDP for Bedrock (default 19132) and TCP for Java (default 25565). This is a performance target, not a measured capacity or simultaneous Java/Bedrock guarantee. The initial policy is one active game server per instance, selectable Java or Bedrock; hosting both at once requires separate worlds and measured resources. Java-to-Bedrock conversion is explicit, never a promise of automatic reverse synchronization or lossless two-way play.

| Operation | Contract |
|---|---|
| Deploy | Resolve an immutable image digest and exact world catalog revision; create instance, firewall and persistent storage; verify downloaded image and selected world; initialize only an empty instance; prepare selected runtime/behavior packs; record provider instance and volume identity. |
| Start | Start from existing durable state, never refresh a played save from the initial catalog; verify actual server/health readiness before reporting running. |
| Stop | Gracefully save and stop the game process, close storage handles, make a consistent backup and verify its R2 checksum. Preserve instance/volume. Stopping a container/VM does not necessarily stop provider billing. |
| Delete | Save and verify a final private backup before removing provider resources. Require explicit authorization for irreversible deletion, distinguish destroy compute from deleting persistent data and backups, and report any remaining billable resources. Do not delete a shared published world. |
| Restore / migrate | Create a fresh instance on any supported provider, load the same verified image, restore the correct private snapshot and packs, and verify runtime/version compatibility before exposing the game port. |

Keep public published world packages separate from per-customer live saves. Back up Java and/or Bedrock authoritative data, pack registrations, runtime state, settings, and map annotations consistently (including Bedrock LevelDB). Never overwrite a live save; no active DB file copying as a valid backup. Private backup catalog, access credentials and billing/provisioning secrets must remain scoped to the control plane/instance and never be embedded in the image or public manifests. Use least privilege for R2 access. Stop/delete operations must be recoverable and idempotent; track actual provider responses rather than treating a local exit code as proof that billing stopped. Maintain immutable software and snapshot identities separately.

### Implemented first deployment prerequisite

CraftMaster's existing `setup worlds` accepts an optional exact catalog name and optional current archive SHA-256, using the existing safe package verifier and existing `CINTER_CRAFTMASTER_SAVES_ROOT` setting for an instance-specific persistent data directory outside Builds. The pinned value must match the current catalog; historical revision restoration will require a private snapshot catalog or immutable revision record, not a silent fallback. Missing names, invalid pins, changed catalog revisions and local modification conflicts fail. No other worlds are fetched. Normal `setup worlds <channel>` and Terminal named-world behavior remain unchanged. This is only initial world acquisition; restart/stop/delete, image assembly, cloud credentials/API integration and private consistent backup/restore remain unimplemented. No image has been built, published or deployed.

## CraftMaster hosting ownership and built-in packs (Drop 11)

**Required implementation order: Server → standalone Endstone → CraftMaster → Cloud and/or Terminal.** Finish the shared runtime and standalone provider acceptance first. CraftMaster owns all Minecraft-specific discovery, conversion, pack installation, Java and Bedrock installation/hosting, process supervision, server policy, test fixtures, reports, and persistent world integration. Terminal is a downstream UI/consumer. Cloud is a downstream deployment, not another hosting implementation. Extract/move actual existing Minecraft code; no dual authored implementations. An installed runtime must not need sibling sources or a Terminal desktop. The build-time dependency on existing Terminal helpers and provider inputs is transitional and must be removed, not hidden behind a second build system.

CraftMaster distributes native CLI products for Mac, Windows and Linux and the provider-independent Linux amd64 container from its own lifecycle. Standalone Setup must reuse compatible shared DevTools or acquire/verify the independently published package (never compile DevTools). This direct acquisition and the full portable CLI/hosting closure are pending. Native Setup/Build/Stage/Test/Publish remain separate. Target TestGrounds and Candlewood through real existing world/pack acceptance; ordinary tests must not recreate a large world. Container and native CLI use the same hosting code and world/pack selection. R2 publishes accepted products and separately selected world packages. Cloud and Terminal need no private hosting implementations.

| Built-in pack | Content / role | Status |
|---|---|---|
| CinterForge Essentials | Communications, shared commands, Terminal and future Book, Card, Binder item definitions plus paired resources | Existing communications and sized Terminal items moved; Book/Card/Binder implementations pending |
| CinterForge Test Grounds | Optional exercise pack: operator-triggered walls/screens, chest and sized Terminal stacks; later exercise all Essentials objects | Fresh-world fixture script and opt-in registration implemented; native proof pending |

Essentials preserves the existing behavior/resource UUIDs and item identities with incremented versions. Test Grounds has a separate behavior UUID and depends on Essentials. Pack source is authored only in `cinterforge-craftmaster/data/bedrock_status_bridge`, `bedrock_terminal_resources` and `bedrock_testgrounds`. Internal compatibility directory names are retained; display names follow the two-pack contract. Normal Essentials installation does not enable Test Grounds or create a fixture. Test Grounds may be explicitly enabled for a selected stopped world. Its operator-only spawn and fixture events remain the established `cinter:terminal_spawn` and `cinter:terminal_smoke`; the current fixture requires suitable loaded clear grass terrain. It does not auto-generate on every startup. User will make a fresh world: remove old relocation/restocking logic and use a new marker for the fresh fixture, not a compatibility migration. Never delete user world files; completed new fixtures remain player-owned. The old Terminal special preparation route is temporarily still used for its existing native acceptance, and must be replaced by the CraftMaster-owned host supervisor.

Current CLI implementation: `./Cinter` or `./Cinter report` serves a read-only localhost Java world report through the existing Python preview server; `./Cinter convert "<world>"` invokes the staged converter and existing map/export validation; `./Cinter start java "<world>"` invokes the staged Java controller, with optional `--check` and `--memory-mib`. Existing saved Java datapacks are preserved. `start bedrock` and explicit pack selection fail closed until the working existing hosting code is moved and its Server/Endstone closure passes real acceptance. The Server deployment preparation script accepts opt-in `--test-grounds` and verified local `--pack` on a stopped, backed-up world. Bedrock inventory/report UI, full hosting API, stand-alone DevTools bootstrap, packaged CLI wrapper, three native acceptance runs, Linux container and R2 hosting publication remain to implement/validate. Book/Card/Binder runtime and native SVG/IF work remain on the roadmap. Creative Suite retained.


## CraftMaster Bedrock acquisition and lifecycle ownership (Drop 12)

The existing lifecycle Bedrock controller, EULA prompt, compatible BDS archive pins, official download transport, ZIP extraction and RakNet LAN discovery are now owned in CraftMaster `data/CinterForgeLifecycleBedrock.py` and `data/CinterForgeBedrockAccess.py`. Terminal host lifecycle imports an explicitly selected, already-acquired sibling/managed CraftMaster source through its existing dependency resolver. Installed Terminal consumes the verified Stage data at the established runtime import locations. No built Terminal is needed to acquire BDS from CraftMaster. Server's deployment candidate reads the same BDS pins from CraftMaster instead of importing the Terminal display controller. This is still a transitional source dependency, not a dependency on a CraftMaster build.

`./Cinter setup bedrock` acquires the pinned official archive for the native platform (Linux x64 for macOS, Linux or Windows x64 otherwise), after explicit CraftMaster installation-scoped consent. The cache belongs to `Builds/CinterForgeCraftMaster/Server/Bedrock/Downloads/`; during Setup only, an exact verified prior Terminal cache archive is moved into the owner location. Terminal Setup and offline Test use the same archive path; Test never downloads a replacement. A local edit to the two owner Setup modules invalidates the Terminal Setup receipt. Official archives are not included in the distributable Stage data.

The moved lifecycle class retains its existing development/smoke process and watchdog behavior and legacy installation paths for current Terminal callers. It is not the final standalone Endstone launch and still has legacy dynamic-version installation methods; do not expose these as complete CraftMaster Bedrock hosting. The larger HTTP/desktop runtime manager, native display provider acquisition, VM ownership, and server controls are not yet migrated; complete the Server/Endstone runtime before cutting those callers over. DevTools direct standalone acquisition and portable CLI/container release remain incomplete. Preserve the Server → standalone Endstone → CraftMaster → Cloud/Terminal architecture, both built-in packs, and all content/Creative Suite roadmap work.


## CraftMaster native Java provider ownership (Drop 13)

The existing pinned native JDK and official Java server acquisition/controller adapter has moved from Terminal to CraftMaster `data/CinterForgeJava.py`. This is the one authored implementation. CraftMaster Setup owns native Java EULA consent, JDK acquisition/verification and pinned server JAR preparation; use the existing Mac shared JDK and existing Linux/Windows owner runtime layout. The verified reference JAR is reused rather than downloaded again. Offline cross-compiler guests remain offline and do not provision a native server. The current Terminal foreign-target host Setup calls the acquired owner module directly; the installed Terminal HTTP/session adapter verifies the actual staged owner module and invokes it through the existing authorized PTY. There is no dependency on a built Terminal for native CraftMaster Java Setup or hosting. Existing installed Terminal Java runtime directories and consent contracts are preserved.

`./Cinter start java "<world>"` requires the prepared, verified pinned native Java runtime and EULA receipt. There is no PATH fallback or download in this standalone launch path. Existing saved Java datapacks remain unchanged; explicit pack selection remains pending. Native Java execution and actual foreign-target acquisition have not been exercised in this drop. The existing Bedrock provider/VM/runtime manager extraction and Server native runtime closure are still the blocking gates for standalone Bedrock hosting, portable CLI distributions, container publication, Books/Cards/Binders and later downstream Terminal/cloud integration. Keep the dependency direction Server → standalone Endstone → CraftMaster → Cloud/Terminal and all other roadmap work, including Creative Suite.

### Java 26.3 and LAN discovery

CraftMaster owns the Java release pin. Java 26.3 replaces 26.2 for server acquisition and generated conversion references. Setup verifies the pinned official metadata and JAR, generates full block and registry reports from that JAR, and records their SHA-256 values in the versioned local datagen receipt. The old 26.2 cache is retained; no 26.2 data is substituted into the 26.3 cache. Build verifies the receipt offline. This is a locally generated provenance/integrity record, not a separately published upstream report checksum. Conversion coverage for the new version must be measured from actual datagen; no parity claim. The existing Java 25 JDK pin remains. Terminal consumes the same staged version and controller; no separate Java version pin or announcer. Normal foreground hosting announces only after server readiness, with the actual listening port, using Minecraft Java LAN multicast (224.0.2.60:4445); the announcement stops on shutdown. Isolated checks and world generation do not announce. Default wildcard binding permits LAN/direct connections; retained owner properties may restrict binding. Cloud deployments can use direct connections; local multicast is not Internet discovery. Native 26.2 startup/check was user-verified, but 26.3 startup, LAN visibility in Minecraft and multiplayer connection still require host acceptance.

## Linux native SVG dependency closure (Drop 15)

Resume the owner dependency order Server → standalone Endstone → CraftMaster → Cloud and/or Terminal. The user has confirmed CraftMaster Java 26.3 client connectivity on macOS after authenticating again; preserve that working source. The user's separate Candlewood and TestGrounds beta publication is in progress, not a prerequisite for Server builds.

Server's existing `./Cinter setup linux` now collects the Linux x64 Cairo shared-library closure from actual installed Debian AMD64 packages in the existing managed DevTools image (or a native Debian-compatible AMD64 producer). It does not build DevTools or create another VM. Each library is checked against installed package inventory, checksum and ELF SONAME, then its exact copied bytes receive a SHA-256 in the native receipt. The receipt records package versions, glibc producer version and acquisition recipe identity; preserve the Debian copyright notices. Cache location: `Builds/CinterForgeServer/Intermediates/Environments/linux/x64/native-cairo/`. Both Linux profiles consume the same verified closure under `python/native/cairo/` inside their existing archives. No glibc or system ELF loader is copied. This does not establish a minimum glibc compatibility version on other distributions. Redistribution obligations, including applicable source/license requirements, remain a release gate.

The current Test uses the relocated `python/native/cairo/lib` as its explicit `LD_LIBRARY_PATH` for the rendering process, checks the copied transitive ELF dependency resolution, renders and inspects real SVG pixels with CairoSVG/Pillow, and checks `/proc/self/maps` for the actual bundled Cairo library. This is an execution gate, not an automatic portable launch contract: downstream consumers still need the final native library environment/entry-point integration. Font configuration/fonts, native OCR, other shared libraries, Mac/Windows Cairo, full Python dependency resolution, application services and standalone Endstone acceptance remain incomplete. Do not report a complete CinterEnv/RuntimeEnv or publish these candidates. The locally verified Debian render used the container's available Python, not the pinned target portable interpreter; the actual target Stage Test remains outstanding. No CraftMaster/Terminal source changes in this slice; Creative Suite and all previously recorded features remain on the roadmap.


## Linux portable Python entrypoint (Drop 17)

The user's Drop 16 clean-machine acceptance is confirmed: HOPE-BUILDER serves the installed Candlewood world and Minecraft on HOPE-DEV connected successfully. This is macOS Java hosting acceptance, not Bedrock, Linux/Windows, or full Server publication acceptance. Preserve CraftMaster and the LevelDB Setup exception unchanged.

Both Linux environment candidate archives now contain a generated, manifest-sealed executable `python/bin/cinter-python`. This is part of the existing owner Build, not a new public lifecycle command or an authored parallel runtime. After extraction of a verified archive, invoke this entrypoint with normal Python arguments (including `-m`); it resolves its own relocated `python/` root, clears inherited host Python and native-loader overrides, sets the bundled Cairo `LD_LIBRARY_PATH`, and `exec`s the existing `python/bin/python` without rewriting the interpreter. It works when the directory has spaces; Linux loader separators `:` and `;` in the root are rejected. A missing interpreter, Cairo library or native receipt fails at launch. Exact package bytes, executable mode and complete Cairo inventory are verified by the existing archive verifier; the launcher is not a per-process integrity verifier. The Stage Test executes the same generated launcher for actual interpreter-prefix checks, pip dependency checks, SVG rasterization and runtime imports; no special test-only Cairo environment injection remains. The render check now verifies every collected Cairo library in the real process maps as well as `ldd`.

This defines the Linux external process entrypoint for future consumers of verified Server products; no existing CraftMaster or Terminal consumer was cut over. Endstone's embedded provider Python remains a separate ABI/dependency-closure issue. The supporting Linux fixture extracted actual interpreter binary/Cairo package bytes through the ZIP verifier and rendered real pixels at a relocated path. It explicitly used the available host Python installation's package directory, not the pinned portable Python closure. Actual target Setup/Build/Stage/Test, font/fontconfig and other native closure, portable console scripts, Mac/Windows, runtime services, standalone Endstone, independent Server publication and consumer restore remain outstanding. No release acceptance receipt or publication was issued.

Drop 17 validation: 14 focused Server checks passed (3.96 s) on the Linux x64 workspace; Python 3.11 grammar parsing passed. The actual `./Cinter setup linux` was attempted and exited 1 on DNS resolution of the existing pinned interpreter download; no target wheel resolution, full environment Build/Stage/Test or publication was performed. Run the four existing phases separately on the maintainer Mac: at this checkpoint each phase intentionally returns nonzero for the still-incomplete environment, even if its candidate-producing portion succeeds. Stop on unexpected failures; do not treat candidate logs as release acceptance.


## Linux target wheel compiler selection (Drop 18)

HOPE-DEV verified the pinned Linux x64 interpreter archive, the existing managed AMD64 guest, all 18 native Cairo libraries, and portable ensurepip. Full CinterEnv dependency resolution and downloads proceeded, and ten source wheels built; `llama-cpp-python==0.3.19` failed because CMake selected unavailable `clang`. The existing Debian AMD64 image declares GCC and G++; Server Setup now checks both in the target environment and explicitly sets `CC=gcc CXX=g++` for Linux pip wheel invocations, leaving macOS and Windows commands unchanged. Scratch cleanup retries transient ENOTEMPTY/EBUSY and preserves the primary exception if cleanup also fails; a cleanup-only error remains fatal. No toolchain rebuild, dependency pin change, or cache purge. Sixteen focused checks passed in the Linux workspace; actual portable wheel compilation and target lifecycle acceptance remain pending. RuntimeEnv remains derived from the full wheel inventory and is not yet a completed deployment.

### macOS native Cairo checkpoint (Drop 22)

Mac ARM64 Setup now acquires Cairo from the existing Server maintainer Homebrew installation (installs the Cairo formula if absent), records the local keg versions and source hashes, collects redistribution notices, and copies the non-system ARM64 dylib closure into the existing Mac environment intermediate directory. Copied load commands use `@loader_path` and the copied libraries are ad-hoc signed. No Homebrew dependency is introduced on consumer machines. Build installs the same exact Setup wheelhouse, includes this receipted closure and generates `python/bin/cinter-python` in both Mac archives. Stage verifies the native file inventory and launcher; Test invokes the relocated pinned interpreter, renders SVG pixels and checks dyld's actual loaded image paths. Native Mac execution is not yet verified. Unresolved Mach-O references or missing notices fail closed. Font resources, other native/executable dependencies, service closure, release signing and actual publication are not completed by this checkpoint.

The Linux producer is running on HOPE-DEV under Drop 20. Do not replace its producer source until Linux Build, Stage and Test have finished: the current archive verifier fingerprints the producer file. While Linux runs, `./Cinter setup mac` on the existing source can acquire Mac wheel candidates independently without using the AMD64 VM. After Linux completes, apply Drop 22 and run Mac Setup again; the verified wheel receipt is reused if unchanged. Run Mac Build, Stage, Test individually, advancing only on the known deliberate incomplete-environment guard. Do not run aggregate Publish until full target closure and acceptance are implemented.

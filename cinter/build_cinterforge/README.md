# build_cinterforge

Build tooling is organized by responsibility instead of keeping every script in this directory.

- `input/` — human-maintained CSV build inputs.
- `interactiveFiction/` — IF toolchain, staging, story products, and publishing.
- `craftmaster/` — CraftMaster server/bootstrap tooling.
- `assets/` — asset generation, normalization, migration, dirty-state, and artwork tooling.
- `runtime/` — browser/runtime dependency and developer-runtime tooling.
- `publishing/` — shared Cloudflare/publishing transport.
- `orchestration/` — update-data/product synchronization, inventory, cache, and validation orchestration.
- `external/` — external assistant/template source synchronization.
- `common/` — shared helpers used across build domains.
- Existing product-specific folders (`dlc/`, `rag/`, `registry/`, `creativeSuite/`, search builders, etc.) remain domain-owned.

The root is intentionally reserved for the primary build/setup entry points and platform bootstrap scripts. Domain scripts may still be executed directly; each establishes the build_cinterforge root on `sys.path` before importing shared modules.

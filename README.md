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

# CinterForge Runtime 0.1.0 — deployment candidate

This deployment candidate packages the existing CinterForge Terminal placement, input and rendering with the Server-owned Endstone entry point. CraftMaster supervises a host worker using the verified Server RuntimeEnv and existing display IO queue. Inside a placed Terminal, `help`, `games`, `play <title>`, `craftmaster [world]` and form exit use that worker; without it, the plugin retains local help-only behavior. The 16 existing story catalog entries use Daniel Lockard's pure JavaScript Z-machine 0.3.2; no WASM, Bocfel, Node runtime or desktop WebView. Story files are acquired directly from the existing catalog and are not redistributed. Native Bedrock commands outside the Terminal retain their previous behavior. Do not install alongside Terminal's display plugin. Books, Cards and Binders remain future work.

Standalone Atlas uses the entire physical screen for map tiles and existing labels/annotations. Clicking a placed Terminal opens the native Atlas Navigation button form (pan, fit, zoom, explicit dimension, Return to Terminal); closing the form does not leave the map. The same screen ID retains its mode, viewport, transcript and IF autosave across ordinary restarts of the same managed Bedrock installation. State lives in the existing display IO area, not a new service. The desktop-hosted legacy map path remains unchanged.

## Compatible prerequisites

- Official BDS 1.26.65.1 (Linux x86-64 or Windows x64), Endstone 0.11.16 with Python 3.11, MediaPlayer 2.3.1 native plugin and its SDK wheel `endstone_mediaplayer-0.1.0-py3-none-any.whl`; Pillow 11.3.0.
- Install dependencies using the hosting provider's supported plugin installation process. Existing pins and archive SHA-256s are in Terminal `host/lifecycle/bedrock_display.py`; the native MediaPlayer and SDK releases are at `https://github.com/ReallocAll/endstone-mediaplayer/releases/tag/v2.3.1`. This candidate does not redistribute those binaries or the official BDS package. A provider must permit both native and Python plugins and their dependencies. No specific provider has been verified.
- Extract the deployment ZIP. Stop the server and back up the entire world and existing pack registrations. The operator runs the following locally on a stopped BDS copy before uploading it if the host does not offer a shell:

```
python prepare.py --server-root /path/to/bds --world /path/to/bds/worlds/WorldName --stopped-and-backed-up
```

This uses the existing pack installer and structure-slot seeder, preserving other pack registry entries. Upload the resulting behavior/resource pack directories and the updated world registration files (or the complete prepared world and packs). Preserve existing provider files. Install the wheel `endstone_cinterforge_runtime-0.1.0-py3-none-any.whl` using the provider's Endstone plugin workflow and the pinned native MediaPlayer/SDK. Start BDS with Endstone using the provider's normal launcher; Terminal, Steam, WebApp and the complete Server backend are not needed by this package.

## Required real acceptance (not yet run)

Run on a disposable existing world, with Terminal shut down. Confirm Endstone loads the native provider and Runtime entry point, the actual MediaPlayer render probe succeeds, the behavior-pack mount probe acknowledges, `/cinter:terminal 2` creates a real item, placement mounts the physical frame panel, clicking opens the form, `help` displays the local response, `games` lists the existing catalog, `play zork1` accepts story commands and quit returns to the prompt, `craftmaster` shows the current Java-source Atlas (use zoom, pan, dimension and exit controls, verify persisted names, colors and bounds), and `exit` closes focus. Restart and confirm screen restoration and no unexpected player inventory loss. Preserve other packs and worlds. Check logs for `CINTERFORGE_DISPLAY_PROVIDER_READY`, `CINTERFORGE_TERMINAL_MOUNT_READY`, and `CINTERFORGE_RUNTIME_STANDALONE_READY`. No green lifecycle acceptance or publishing until this succeeds. CraftMaster-managed native gameplay remains the acceptance gate for the restored IF and maps.

# Steam publishing (public)

This publisher is available from a standalone **CinterForge** checkout; Cinter is not required.

Configure your own Steamworks app/depot IDs in `steam_publish_config.json` or supply
`--steam-publish-config /absolute/path/to/your/config.json`. No CinterForge production
Steam IDs or credentials are embedded in the public defaults. The uploader does not
fall back to official CinterForge app or depot IDs: provide your own IDs explicitly.

Store your Steam credentials and SteamCMD path outside Git in `~/dev/config.json`,
using the existing `providers.steam.env` mapping:

```json
{
  "providers": {
    "steam": {
      "env": {
        "CINTERFORGE_STEAM_ACCOUNT": "YOUR_STEAM_ACCOUNT",
        "CINTERFORGE_STEAM_PASSWORD": "YOUR_STEAM_PASSWORD",
        "CINTERFORGE_STEAMCMD_PATH": "/absolute/path/to/steamcmd.sh"
      }
    }
  }
}
```

From the CinterForge repository root:

```sh
CinterForgeServer/cinter/build_cinterforge/publishing/steam/upload_to_steam.sh --target app --platform mac --dry-run
```

`--dry-run` prepares a local upload plan without logging into Steam.
Actual publishing requires credentials and SteamCMD. Local Update Data,
Update Assets, Update Artwork, Build, and Pack staging do not use this publisher.

Cinter invokes this public publisher through `./Cinter steam-publish`, with an explicit
publishing configuration. The obsolete private Cinter Steam uploader is retired.

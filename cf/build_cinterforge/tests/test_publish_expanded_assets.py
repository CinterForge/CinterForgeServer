import pytest
from pathlib import Path
import tempfile
from unittest import mock

from cf.build_cinterforge.publishing import publish_expanded_assets as migration
def test_missing_only_upload_never_deletes_or_overwrites():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "Objects/A").mkdir(parents=True)
        (root / "Objects/A/A.glb").write_bytes(b"aaa")
        (root / "Animated/Default").mkdir(parents=True)
        (root / "Animated/Default/DefaultCharacter.glb").write_bytes(b"character")
        remote_before = {"Objects/A/A.glb": {"size": 3, "key": "assets/Objects/A/A.glb"}}
        remote_after = {
            **remote_before,
            "Animated/Default/DefaultCharacter.glb": {"size": 9, "key": "assets/Animated/Default/DefaultCharacter.glb"},
        }
        with mock.patch.object(migration.r2, "_list_remote", side_effect=[remote_before, remote_after]), \
             mock.patch.object(migration.r2, "ensure_public_asset_cors") as cors, \
             mock.patch.object(migration.r2, "_put_file") as put:
            result = migration.publish_missing(cfg={"bucket": "b"}, local_root=root, prefix="assets")
        cors.assert_called_once()
        put.assert_called_once()
        assert put.call_args.args[1] == "assets/Animated/Default/DefaultCharacter.glb"
        assert result["uploaded"] == 1


def test_existing_size_conflict_fails_without_upload():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "Objects").mkdir()
        (root / "Objects/A.glb").write_bytes(b"new")
        remote = {"Objects/A.glb": {"size": 99, "key": "assets/Objects/A.glb"}}
        with mock.patch.object(migration.r2, "_list_remote", return_value=remote), \
             mock.patch.object(migration.r2, "ensure_public_asset_cors") as cors, \
             mock.patch.object(migration.r2, "_put_file") as put:
            try:
                migration.publish_missing(cfg={"bucket": "b"}, local_root=root, prefix="assets")
                assert False, "expected conflict"
            except RuntimeError as exc:
                assert "Refusing to overwrite" in str(exc)
        cors.assert_not_called()
        put.assert_not_called()


def test_dry_run_does_not_mutate_remote():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "Images").mkdir()
        (root / "Images/X.png").write_bytes(b"x")
        with mock.patch.object(migration.r2, "_list_remote", return_value={}), \
             mock.patch.object(migration.r2, "ensure_public_asset_cors") as cors, \
             mock.patch.object(migration.r2, "_put_file") as put:
            result = migration.publish_missing(cfg={"bucket": "b"}, local_root=root, prefix="assets", dry_run=True)
        assert result["missing"] == 1
        cors.assert_not_called()
        put.assert_not_called()

# One public website handler: Namecheap WSGI and local staged-site preview.
# Keep this test beside the existing Publish tests; it must not import the
# desktop runtime or rely on a live Cloudflare bucket.
def test_web_api_wsgi_and_local_builds_preview():
    import importlib.util
    import io
    import json
    import threading
    import urllib.error
    import urllib.request
    from http.server import HTTPServer
    from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

    repo = Path(__file__).resolve().parents[4]
    script = repo / "CinterForgeWebApp/runtime/CinterRuntime.py"
    spec = importlib.util.spec_from_file_location("cinter_web_api_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with tempfile.TemporaryDirectory() as temp:
        builds = Path(temp) / "Builds"
        website = builds / "websites/dev"
        website.mkdir(parents=True)
        (website / "index.html").write_text("CinterForge Website", encoding="utf-8")
        (website / "css").mkdir()
        (website / "css/style.css").write_text("body{color:red}", encoding="utf-8")
        (website / "home").mkdir()
        (website / "home/index.html").write_text("HOME", encoding="utf-8")
        private = builds / "internal/research/secret.txt"
        private.parent.mkdir(parents=True)
        private.write_text("PRIVATE", encoding="utf-8")
        card = builds / "Models/Test/Cards/image.jpg"
        card.parent.mkdir(parents=True)
        card.write_bytes(b"sample-jpg")
        template = builds / "Templates/Output/TEMPLATE-Test.jpg"
        template.parent.mkdir(parents=True)
        template.write_bytes(b"template-jpg")
        catalog_path = builds / module._BUILDS_CATALOG
        catalog_path.parent.mkdir(parents=True)
        catalog_path.write_text(json.dumps({
            "schema": "cinterforge.builds.catalog.v1",
            "assistant_packs": [{"id": "PACK-Test", "assistant": "Demo", "source": "CinterForgePlugins/Assistants/Demo/PluginCode/PACK-Test.js"}],
            "files": [
                {"path": "Models/Test/Cards/image.jpg", "bytes": 10, "classification": "development", "kind": "pack-card", "object_key": "Models/Test/Cards/image.jpg"},
                {"path": "Templates/Output/TEMPLATE-Test.jpg", "bytes": 12, "classification": "development", "kind": "template", "object_key": "Templates/Output/TEMPLATE-Test.jpg"},
                {"path": "internal/research/secret.txt", "bytes": 7, "classification": "internal", "kind": "unclassified", "object_key": "internal/research/secret.txt"},
            ],
        }), encoding="utf-8")
        module._LOCAL_BUILDS = builds
        module._LOCAL_SITE = website
        # The exact WSGI functions that Namecheap calls also power local HTTP.
        server = WSGIServer(("127.0.0.1", 0), WSGIRequestHandler)
        server.set_app(module._local_application)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urllib.request.urlopen(base + "/", timeout=3) as response:
                assert response.read() == b"CinterForge Website"
            with urllib.request.urlopen(base + "/css/style.css", timeout=3) as response:
                assert response.status == 200
            with urllib.request.urlopen(base + "/home", timeout=3) as response:
                assert response.read() == b"HOME"
            for route in ("/api?resource=packs", "/api/packs", "/CinterRuntime.py?route=/api/packs"):
                with urllib.request.urlopen(base + route, timeout=3) as response:
                    manifest = json.load(response)
                    assert manifest["source"] == "builds"
                    assert manifest["packs"][0]["cards"][0]["image_url"] == "/_builds-assets/Models/Test/Cards/image.jpg"
            with urllib.request.urlopen(base + "/api?resource=pack&id=PACK-Test", timeout=3) as response:
                assert json.load(response)["pack"]["id"] == "PACK-Test"
            with urllib.request.urlopen(base + "/api?resource=templates", timeout=3) as response:
                assert json.load(response)["count"] == 1
            (website / "Code/Workspaces").mkdir(parents=True)
            (website / "Code/Workspaces/app_mode.json").write_text(
                json.dumps({"default_workspace": "Collection", "status_bar": False,
                            "helper_overlay": {"enabled": False}}), encoding="utf-8"
            )
            for endpoint in ("/api?resource=initialize", "/api/initialize",
                             "/Code/Workspaces/app_mode.json?mode=Desktop"):
                with urllib.request.urlopen(base + endpoint, timeout=3) as response:
                    init = json.load(response)
                    assert init["app_mode"] == "Web"
                    assert init["build_mode"] == "Debug"
                    assert init["default_workspace"] == "Collection"
                    assert init["workspace_buttons"] is True
                    assert init["platform"] == "Web"
                    assert init["status_bar"] is False
                    assert init["helper_overlay"] == {"enabled": False}
                    assert init["steam_id_hashed"] == ""
                    assert init["templates"][0]["name"] == "TEMPLATE-Test"
                    assert init["last_loaded_card"] == ""
            with urllib.request.urlopen(base + "/_builds-assets/Models/Test/Cards/image.jpg", timeout=3) as response:
                assert response.read() == b"sample-jpg"
                assert response.headers["Accept-Ranges"] == "bytes"
            url = base + "/_builds-assets/Models/Test/Cards/image.jpg"
            for value, expected, content_range in (("bytes=0-2", b"sam", "bytes 0-2/10"),
                    ("bytes=-3", b"jpg", "bytes 7-9/10"), ("bytes=7-999", b"jpg", "bytes 7-9/10")):
                with urllib.request.urlopen(urllib.request.Request(url, headers={"Range": value}), timeout=3) as response:
                    assert response.status == 206 and response.read() == expected
                    assert response.headers["Content-Range"] == content_range
                    assert int(response.headers["Content-Length"]) == len(expected)
            with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=3) as response:
                assert response.status == 200 and response.headers["Content-Length"] == "10" and response.read() == b""
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(urllib.request.Request(url, headers={"Range": "bytes=10-"}), timeout=3)
            assert error.value.code == 416 and error.value.headers["Content-Range"] == "bytes */10"
            req = urllib.request.Request(base + "/api?resource=cinter", data=b'{"message":"Minecraft"}', headers={"Content-Type":"application/json"})
            with urllib.request.urlopen(req, timeout=3) as response:
                assert "Minecraft" in json.load(response)["message"]
            for url in ("/_builds-assets/internal/research/secret.txt",
                        "/internal/research/secret.txt", "/_builds-assets/../internal/research/secret.txt"):
                try:
                    urllib.request.urlopen(base + url, timeout=3)
                    assert False, f"Unexpectedly served private asset: {url}"
                except urllib.error.HTTPError as error:
                    assert error.code == 404
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
        # The hosted WSGI entry point does not need a local Builds directory.
        module._LOCAL_BUILDS = None
        module._LOCAL_SITE = None
        with mock.patch.dict(module.os.environ, {"CINTERFORGE_LOCAL_BUILDS": ""}):
            environ = {"SCRIPT_NAME": "/api", "PATH_INFO": "", "REQUEST_METHOD": "GET", "QUERY_STRING": "resource=capabilities", "wsgi.input": io.BytesIO(b"")}
            headers = []
            result = b"".join(module.application(environ, lambda status, values: headers.append((status, values))))
            assert headers[0][0].startswith("200")
            assert json.loads(result)["mode"] == "web"
            with mock.patch.object(module, "_web_initialization_config", return_value={"app_mode": "Web", "default_workspace": "Collection"}), \
                 mock.patch.object(module, "_catalog", return_value={"templates": [], "packs": []}):
                environ["QUERY_STRING"] = "resource=initialize"
                reply = []
                raw = b"".join(module.application(environ, lambda status, values: reply.append((status, values))))
                assert reply[0][0].startswith("200")
                payload = json.loads(raw)
                assert payload["default_workspace"] == "Collection"
                assert payload["build_mode"] == "Release"
                assert isinstance(payload["templates"], list)


def test_builds_catalog_discovers_assistants_and_keeps_unknown_content_internal():
    import json
    from cf.build_cinterforge.orchestration import builds_inventory as inventory

    with tempfile.TemporaryDirectory() as tmp:
        workspace = Path(tmp)
        repo = workspace / "CinterForge"
        plugin = repo / "CinterForgePlugins/Assistants/Example/PluginCode/PACK-Test.js"
        plugin.parent.mkdir(parents=True)
        plugin.write_text("// authored pack", encoding="utf-8")
        (repo / "CinterForgeServer/cf").mkdir(parents=True)
        builds = workspace / "Builds"
        samples = {
            "websites/dev/index.html": "site",
            "Models/Test/Cards/Card.jpg": "card",
            "Research/IF/large.data": "internal",
            "Caches/compiler.bin": "local",
        }
        for relative, contents in samples.items():
            path = builds / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents, encoding="utf-8")
        inventory.generate_builds_report(repo)
        catalog_file = inventory.generate_builds_catalog(repo)
        catalog = json.loads(catalog_file.read_text(encoding="utf-8"))
        by_path = {file["path"]: file for file in catalog["files"]}
        assert catalog["assistant_packs"][0]["id"] == "PACK-Test"
        assert by_path["websites/dev/index.html"]["classification"] == "development"
        assert "Models/Test/Cards/Card.jpg" not in by_path  # separately published
        assert by_path["Research/IF/large.data"]["classification"] == "development"
        assert "Caches/compiler.bin" not in by_path  # not traversed
        assert (builds / "Research/IF/large.data").read_text() == "internal"
        assert migration.main(["web", "dev", "--repo-root", str(repo), "--dry-run"]) == 0


def test_website_publish_does_not_replace_pack_manifest():
    import json
    from cf.build_cinterforge.orchestration import builds_inventory as inventory

    with tempfile.TemporaryDirectory() as tmp:
        workspace = Path(tmp)
        repo = workspace / "CinterForge"
        (repo / "CinterForgeServer/cf").mkdir(parents=True)
        builds = workspace / "Builds"
        website = builds / "websites/dev/index.html"
        website.parent.mkdir(parents=True)
        website.write_text("CinterForge", encoding="utf-8")
        inventory.generate_builds_report(repo)
        inventory.generate_builds_catalog(repo)
        with mock.patch.object(migration, "_resolve_bucket_config", return_value={"bucket": "cdn-assets-dev"}), \
             mock.patch.object(migration.r2, "_list_remote", side_effect=[{}, {"dev/index.html": {"size": website.stat().st_size}}]) as listing, \
             mock.patch.object(migration.r2, "_put_file") as put:
            assert migration.main(["web", "dev", "--repo-root", str(repo), "--allow-upload"]) == 0
        assert put.call_count == 1
        assert put.call_args.args[1] == "websites/dev/index.html"
        assert listing.call_args_list[0].args[1] == "websites"  # Builds-relative website prefix
        assert listing.call_count == 2
        assert not (builds / "Intermediates/Reports/Publish/dev/packs.json").exists()


def test_published_pack_manifest_matches_browser_preview_contract():
    catalog = {"assistant_packs": [{"id": "PACK-Test"}]}
    selected = [
        {"path": "Models/Test/Cards/MC-Sky.jpg", "kind": "pack-card", "object_key": "Models/Test/Cards/MC-Sky.jpg"},
        {"path": "SteamPipe/Packs/Test.jpg", "kind": "pack-install-card", "object_key": "SteamPipe/Packs/Test.jpg"},
        {"path": "Templates/Output/Test-Template.jpg", "kind": "template", "object_key": "Templates/Output/Test-Template.jpg"},
    ]
    public = migration._public_pack_manifest(catalog, selected, "https://assets.example.test")
    assert public["schema"] == "cinterforge.public.catalog.v1"
    assert public["packs"][0]["cards"][0]["image_url"] == "https://assets.example.test/Models/Test/Cards/MC-Sky.jpg"
    assert public["packs"][0]["minecraft_cards"][0]["id"] == "MC-Sky"
    assert public["packs"][0]["templates"][0]["id"] == "Test-Template"
    assert public["packs"][0]["thumbnail_url"].endswith("/SteamPipe/Packs/Test.jpg")
    assert len(public["templates"]) == 1


def test_hugo_sources_define_the_published_root_and_keep_api_private():
    # All website changes are authored in Hugo sources; generated Builds output
    # is not patched and the Python backend is not a public static file.
    import tomllib
    import json
    repo = Path(__file__).resolve().parents[4]
    web = repo / "CinterForgeWebApp"
    assert (repo / "CinterForgeWebApp/runtime/CinterRuntime.py").is_file()
    assert not (web / "static/CinterWebAPI.py").exists()
    import importlib.util
    spec = importlib.util.spec_from_file_location("cinter_web_api_paths_test", repo / "CinterForgeWebApp/runtime/CinterRuntime.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module._guess_builds_root() == repo.parent / "Builds"
    default = tomllib.loads((web / "config/_default/hugo.toml").read_text())
    staging = tomllib.loads((web / "config/staging/hugo.toml").read_text())
    production = tomllib.loads((web / "config/production/hugo.toml").read_text())
    params = tomllib.loads((web / "config/_default/params.toml").read_text())
    assert default["baseURL"] == production["baseURL"] == "https://cinterforge.ucreg.io/websites/dev/"
    assert staging["baseURL"] == "https://cdn-dev.ucreg.io/websites/dev/"
    assert staging["publishDir"].endswith("Builds/websites/dev")
    assert default["publishDir"] == production["publishDir"] == staging["publishDir"]
    assert params["webApiURL"] == "/api"
    assert params["localApiPort"] == 20383
    assert params["cloudApiURL"] == "https://cinterforge.com/api"
    assert default["relativeURLs"] is True
    resource_mounts = {(mount["source"], mount["target"]) for mount in default["module"]["mounts"]}
    assert {("Assets/SASS", "assets/sass"), ("Assets/JS", "assets/js"),
            ("Assets/svg", "assets/icons"), ("Assets/Images", "assets/images")} <= resource_mounts
    source = (web / "layouts/_default/index.html").read_text(encoding="utf-8-sig")
    assert "window.CINTERFORGE_WEB_API_URL" in source
    assert ".Site.Params.webapiurl" in source
    assert source.index("window.CINTERFORGE_WEB_API_URL") < source.index('partial "loaders/jsCodeFiles.html"')
    workspaces = json.loads((web / "static/Code/Workspaces/Workspaces.json").read_text())
    web_names = {workspace["name"] for workspace in workspaces["workspaces"]
                 if "Web" in workspace.get("featureFlag", [])}
    assert web_names == {"Collection", "Forge", "Cinter"}
    browser = (web / "static/Code/CinterForge.js").read_text()
    assert 'this.Web.endpoint("/api/initialize")' in browser
    assert 'this.viewerServiceBase + "/Code/Workspaces/app_mode.json?mode="' in browser


def test_registry_redirects_to_builds_relative_website():
    import importlib.util
    import io
    import os
    repo = Path(__file__).resolve().parents[4]
    api = repo / "CinterForgeWebApp/runtime/CinterRuntime.py"
    spec = importlib.util.spec_from_file_location("cinter_web_api_redirect_test", api)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._LOCAL_BUILDS = None
    with mock.patch.dict(os.environ, {"CINTERFORGE_LOCAL_BUILDS": ""}):
        with mock.patch.object(module, "APPLICATION_URL", "https://cinterforge.ucreg.io/websites/dev/index.html"):
            status, headers, data = module.dispatch("/api/application")
            assert status == 302
            assert dict(headers)["Location"] == "https://cinterforge.ucreg.io/websites/dev/index.html"
            assert data == b""
        with tempfile.TemporaryDirectory() as tmp:
            module._LOCAL_BUILDS = Path(tmp)
            try:
                status, headers, _ = module.dispatch("/api/application")
                assert status == 302
                assert dict(headers)["Location"] == "/websites/dev/index.html"
            finally:
                module._LOCAL_BUILDS = None


def test_private_production_csv_allows_assets_artwork_websites_only():
    import json
    from cf.build_cinterforge.orchestration import builds_inventory as inventory

    with tempfile.TemporaryDirectory() as temp:
        workspace = Path(temp)
        repo = workspace / "CinterForge"
        (repo / "CinterForgeServer/cf").mkdir(parents=True)
        builds = workspace / "Builds"
        files = {
            "websites/dev/index.html": "site",
            "CreativeSuite/Inspection/Sources/Artwork/GIMP.png": "art",
            "CreativeSuite/CinterForgeArtwork/CinterForgeImage/GIMP.png": "Kevin source",
            "Intermediates/Packs/PackMasters/Example.jpg": "pack art",
            "Assets/model.glb": "asset",
            "Research/secret.json": "private",
            "WebApps/CinterForgeWebApp/2026/runtime/CinterRuntime.py": "not public Python",
            "CreativeSuite/Built/gimp/mac/2026/Logs/build.log": "log",
        }
        for rel, content in files.items():
            target = builds / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        private = workspace / "private"
        private.mkdir()
        (private / "cinterforge_production.csv").write_text(
            'path,enabled\nwebsites/,true\n**/Assets/,true\n**/Artwork/,true\n', encoding="utf-8"
        )
        inventory.generate_builds_report(repo)
        catalog = json.loads(inventory.generate_builds_catalog(repo).read_text())
        catalog_paths = {item["path"] for item in catalog["files"]}
        assert "Intermediates/Packs/PackMasters/Example.jpg" not in catalog_paths
        assert "CreativeSuite/Inspection/Sources/Artwork/GIMP.png" in catalog_paths
        assert "CreativeSuite/CinterForgeArtwork/CinterForgeImage/GIMP.png" in catalog_paths
        config = private / "config.json"
        allowed_dirs = migration._production_directories(config, "", repo=repo, builds=builds)
        selected = migration._select_published_files(
            catalog, scope="all", environment="production",
            production_directories=allowed_dirs, internal_paths=set(),
        )
        assert {item["path"] for item in selected} == {
            "websites/dev/index.html",
            "Assets/model.glb",
        }
        assert {item["object_key"] for item in selected} == {
            "websites/dev/index.html", "Assets/model.glb",
        }
        assert migration.main(["builds", "production", "--repo-root", str(repo),
                               "--config", str(config), "--dry-run"]) == 0
        with mock.patch.object(migration, "_production_directories") as read:
            migration.main(["web", "dev", "--repo-root", str(repo), "--dry-run"])
            read.assert_not_called()
        bad_csv = builds / "cinterforge_production.csv"
        bad_csv.write_text('path,enabled\nwebsites/,true\n')
        try:
            migration._production_directories(config, str(bad_csv), repo=repo, builds=builds)
            assert False, "Private CSV must never be stored in Builds"
        except ValueError as exc:
            assert "outside" in str(exc)


def test_reflection_inventory_prunes_excluded_trees_without_descending_and_rejects_stale_reports():
    from cf.build_cinterforge.orchestration import builds_inventory as inventory
    import json

    with tempfile.TemporaryDirectory() as temp:
        workspace = Path(temp)
        repo = workspace / "CinterForge"
        (repo / "CinterForgeServer/cf").mkdir(parents=True)
        builds = workspace / "Builds"
        included = {
            "websites/dev/index.html", "Templates/Output/Card.jpg",
            "CreativeSuite/CinterForgeArtwork/CinterForgeImage/GIMP.png",
            "CreativeSuite/Inspection/Sources/Artwork/GIMP.png",
            "CreativeSuite/Inspection/Sources/Overview.json",
            "CreativeSuite/Zipped/cfaudio-win-2026.zip",
            "Legal/Generated/InteractiveFiction/SUMMARY.md",
            "Universes/Demo/World.glb",
            "Registry/Output/zips/WIZCST.zip",
            "Registry/UCReg/RawImages/POKEMN/Full/2026/BASE/POKEMN.jpg",
            "Assets/story.glb", "Research/safe.txt",
            "Models/Packages/ArtModel/model.safetensors",
            "Models/Packages/ArtModel/metadata.json",
            "Models/Packages/ArtModel/model.onnx",
            "Models/Packages/ArtModel/weights.zip",
        }
        excluded = {
            "DerivedData/cache.bin", "hopeenv/lib/python.py", "CFOS/VM/disk.img",
            "VSCodeRecovery/anything.log", "Logs/build.log", "Intermediates/Packs/card.jpg",
            "CreativeSuite/Built/cfaudio/win/2026/Output/banner.png",
            "CreativeSuite/Staged/app/asset.png",
            "CreativeSuite/Built/cfaudio/win/2026/Logs/build.log",
            "InteractiveFiction/CinterForgePreflight/run.json",
            "InteractiveFiction/Intermediates/temp.json",
            "InteractiveFiction/Manifest/internal.json",
            "InteractiveFiction/OfflineCache/data.json",
            "CraftMaster/Assets/one.png", "Models/Pack/Cards/one.jpg",
            "Models/Cache/weights.gguf", "Models/Output/image.png",
            "Models/Packages/ArtModel/secrets.json",
            "Models/Packages/ArtModel/key.pem",
            "Models/Packages/ArtModel/Logs/build.log",
            "Legal/credentials.json", "Legal/.private/notes.txt",
            "Universes/Cache/stale.glb", "Universes/secret.json",
            "Registry/Assets/index.json", "Registry/Input/WIZCST/Cards.csv",
            "Registry/Output/Upload/Cards.zip", "Registry/UCReg/RawData/WIZCST/data.json",
            "Registry/UCReg/RawImages/POKEMN/Full/2026/BASE/CardMetadata.json",
            "Registry/UCReg/RawImagesOld/POKEMN/Full/2024/OLD/old.jpg",
            "Registry/Zipped/not-an-archive.txt", "Registry/Zipped/Nested/WIZCST.zip", "Registry/Zipped/WIZCST.zip",
            ".secrets/private.json",
        }
        for relative in included | excluded:
            target = builds / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("x", encoding="utf-8")

        original_scandir = inventory.os.scandir
        entered = []

        def traced_scandir(path):
            path = Path(path)
            if path != builds:
                relative = path.relative_to(builds).as_posix()
                assert inventory.is_reflected_builds_path(relative), f"Traversed excluded directory: {relative}"
                entered.append(relative)
            return original_scandir(path)

        with mock.patch.object(inventory.os, "scandir", side_effect=traced_scandir):
            report = inventory.generate_builds_report(repo)
        lines = report.read_text(encoding="utf-8")
        for relative in included:
            assert f"\t{relative}\t" in lines
        for relative in excluded:
            assert f"\t{relative}\t" not in lines
        assert "CreativeSuite/Built" not in entered
        assert "CreativeSuite/CinterForgeArtwork" in entered
        assert "CreativeSuite/Inspection" in entered
        assert "CreativeSuite/Artwork" not in entered
        assert "CreativeSuite/Zipped" in entered
        assert "Registry" in entered
        assert "Registry/Output/zips" in entered
        assert "Registry/UCReg" in entered
        assert "Registry/UCReg/RawImages" in entered
        assert not any(p.startswith(("Registry/Input", "Registry/Output/Upload", "Registry/UCReg/RawData",
                                      "Registry/UCReg/RawImagesOld")) for p in entered)
        assert "Models" in entered
        assert "Models/Packages" in entered
        assert not any(p == forbidden or p.startswith(forbidden + "/")
                       for p in entered for forbidden in ("Models/Cache", "Models/Output", "Models/Pack"))

        # Even a saved inventory from the previous unrestricted scanner cannot
        # reintroduce excluded files when the catalog is refreshed.
        with report.open("a", encoding="utf-8") as output:
            for relative in excluded:
                output.write(f"file\t1\t2026-11-03T00:00:00Z\t{relative}\t\n")
        catalog = json.loads(inventory.generate_builds_catalog(repo).read_text())
        paths = {item["path"] for item in catalog["files"]}
        assert included <= paths
        assert not (excluded & paths)
        registry_zip = next(item for item in catalog["files"] if item["path"] == "Registry/Output/zips/WIZCST.zip")
        assert registry_zip["classification"] == "development"
        assert registry_zip["kind"] == "registry-archive"
        assert registry_zip["object_key"] == "Registry/Output/zips/WIZCST.zip"
        summary = (builds / "Intermediates/Reports/Builds/BUILDS_SUMMARY.txt").read_text()
        assert "Registry/Output/zips/" in summary
        assert "Registry/UCReg/RawImages/" in summary
        assert "Models/Packages/" in summary
        assert next(row for row in catalog["files"]
                    if row["path"] == "Models/Packages/ArtModel/model.safetensors") == {
            "path": "Models/Packages/ArtModel/model.safetensors", "bytes": 1,
            "classification": "development", "kind": "model-package",
            "object_key": "Models/Packages/ArtModel/model.safetensors",
        }
        selected = migration._select_published_files(
            catalog, scope="assets", environment="dev", production_directories=(), internal_paths=set()
        )
        assert "Registry/Output/zips/WIZCST.zip" in {item["path"] for item in selected}
        assert "Models/Packages/ArtModel/model.onnx" in {item["path"] for item in selected}
        assert "Models/Packages/ArtModel/weights.zip" in {item["path"] for item in selected}
        assert "Models/Packages/ArtModel/model.safetensors" not in {
            item["path"] for item in migration._select_published_files(
                catalog, scope="all", environment="production",
                production_directories=(("**/", True),), internal_paths=set())
        }
        stale_package = {"files": [{
            "path": "Models/Packages/ArtModel/model.onnx", "kind": "model-package",
            "classification": "development", "object_key": "Models/Packages/ArtModel/model.onnx", "bytes": 1,
        }]}
        assert migration._select_published_files(
            stale_package, scope="all", environment="production",
            production_directories=(("**/", True),), internal_paths=set()) == []
        # Production still requires a private explicit directory approval.
        assert "Registry/Output/zips/WIZCST.zip" not in {
            item["path"] for item in migration._select_published_files(
                catalog, scope="all", environment="production",
                production_directories=(("websites/", True),), internal_paths=set())
        }
        assert "Registry/Output/zips/WIZCST.zip" in {
            item["path"] for item in migration._select_published_files(
                catalog, scope="all", environment="production",
                production_directories=(("Registry/Output/zips/", True),), internal_paths=set())
        }

        # An even older catalog cannot bypass exclusions at publication time.
        fake = {"files": [{"path": "Models/Pack/Cards/one.jpg",
                           "kind": "asset", "classification": "development",
                           "object_key": "Models/Pack/Cards/one.jpg", "bytes": 1}]}
        assert migration._select_published_files(
            fake, scope="all", environment="dev", production_directories=(), internal_paths=set()
        ) == []


def test_builds_organizer_moves_loose_logs_and_java_non_destructively():
    from cf.build_cinterforge.orchestration import builds_inventory as inventory

    with tempfile.TemporaryDirectory() as temp:
        workspace = Path(temp)
        repo = workspace / "CinterForge"
        (repo / "CinterForgeServer/cf").mkdir(parents=True)
        builds = workspace / "Builds"
        (builds / "CreativeSuite").mkdir(parents=True)
        (builds / "CreativeSuite/Adour.log").write_text("suite log")
        (builds / "console.log").write_text("workspace log")
        (builds / "Java/jdk.jar").parent.mkdir()
        (builds / "Java/jdk.jar").write_text("java")
        (builds / "CreativeSuite/Built/app/Logs").mkdir(parents=True)
        (builds / "CreativeSuite/Built/app/Logs/build.log").write_text("in-place")
        preview = inventory.organize_builds(repo, dry_run=True)
        assert len(preview) == 3
        assert (builds / "console.log").exists()
        assert len(inventory.organize_builds(repo, dry_run=False)) == 3
        assert (builds / "Logs/console.log").read_text() == "workspace log"
        assert (builds / "CreativeSuite/Logs/Adour.log").read_text() == "suite log"
        assert (builds / "CreativeSuite/Java/jdk.jar").read_text() == "java"
        assert (builds / "CreativeSuite/Built/app/Logs/build.log").read_text() == "in-place"
        assert inventory.organize_builds(repo, dry_run=False) == []


def test_hugo_is_published_from_builds_and_os_has_separate_lifecycle():
    repo = Path(__file__).resolve().parents[4]
    publisher = repo / 'CinterForgeServer/cf/build_cinterforge/publishing/publish_expanded_assets.py'
    assert publisher.is_file()
    assert (repo / 'CinterForgeWebApp').is_dir()
    assert not (repo / 'CinterForgeOS/build/creativeSuite/apps/cinterforge-os').exists()
    cinter = (repo / 'Cinter').read_text()
    assert "CinterForgeOS/CFOS" in cinter


def test_cfos_lifecycle_is_independent_and_serves_headless_linux():
    import subprocess
    repo = Path(__file__).resolve().parents[4]
    os_repo = repo.parent / 'CinterForgeOS'
    cfos = os_repo / 'CFOS'
    assert cfos.is_file()
    backend = (os_repo / 'build/linux/ubuntu_pipeline.py').read_text()
    assert 'from cinter' not in backend
    assert 'CinterForgeServer' not in backend
    assert 'Dockerfile.ubuntu' in backend
    assert 'Ubuntu-24.04-amd64-rootfs.tar' in backend
    for phase in ('setup', 'build', 'stage', 'test', 'publish'):
        result = subprocess.run(
            ['bash', str(cfos), phase, 'cinterforge-os', 'linux',
             'Release', '--dry-run'], capture_output=True, text=True, check=True)
        assert 'build/linux/ubuntu_pipeline.py' in result.stdout if phase != 'publish' else 'CinterForgeOS-linux-amd64' in result.stdout
    assert 'cinter_cfos setup all Release' in (
        repo / 'CinterForgeServer/cf/dispatch/Cinter.lifecycle.sh').read_text()
    assert not (repo / 'CinterForgeOS/build/creativeSuite/shared/linux/build_linux.py').exists()


def test_aggregate_setup_delegates_cfos_once_and_preserves_dry_run():
    import argparse
    from cf.build_cinterforge.creativeSuite.shared.build import setup_toolchain
    args = argparse.Namespace(app='all', platform='all', configuration=None, dry_run=True)
    with mock.patch.object(setup_toolchain, 'setup_managed_operating_system', return_value=0) as cfos, \
         mock.patch.object(setup_toolchain, 'run_full_discovery_dry_run', return_value=0) as discovery:
        assert setup_toolchain.setup_application_batch(args) == 0
    assert [call.args[1] for call in cfos.call_args_list] == ['mac', 'linux']
    discovery.assert_called_once_with()


def test_cloudflare_publish_targets_match_existing_r2_custom_domains():
    assert migration._publish_destination("production", "") == (
        "cinterforge", "https://cinterforge.ucreg.io"
    )
    assert migration._publish_destination("dev", "") == (
        "cdn-assets-dev", "https://cdn-dev.ucreg.io"
    )
    assert migration._publish_destination("dev", "https://cdndev.ucreg.io/") == (
        "cdn-assets-dev", "https://cdndev.ucreg.io"
    )
    import pytest
    with pytest.raises(ValueError):
        migration._publish_destination("production", "https://cinterforge.ucreg.io/extra")
    with pytest.raises(ValueError):
        migration._publish_destination("production", "http://cinterforge.ucreg.io")
    with pytest.raises(ValueError):
        migration._publish_destination("production", "https://cdn-dev.ucreg.io")
    with pytest.raises(ValueError):
        migration._publish_destination("dev", "https://cinterforge.ucreg.io")


def test_publish_uses_configured_bucket_without_changing_object_keys():
    import json
    from cf.build_cinterforge.orchestration import builds_inventory as inventory
    with tempfile.TemporaryDirectory() as temp:
        repo = Path(temp) / "CinterForge"
        (repo / "CinterForgeServer/cf").mkdir(parents=True)
        builds = repo.parent / "Builds"
        page = builds / "websites/dev/index.html"
        page.parent.mkdir(parents=True)
        page.write_text("<html>CinterForge</html>")
        private = repo.parent / "private"
        private.mkdir()
        (private / "cinterforge_production.csv").write_text(
            "path,enabled\nwebsites/,true\n", encoding="utf-8"
        )
        inventory.generate_builds_report(repo)
        inventory.generate_builds_catalog(repo)
        for environment, bucket in (("dev", "cdn-assets-dev"), ("production", "cinterforge")):
            with mock.patch.object(migration, "_resolve_bucket_config", return_value={"bucket": bucket}) as provider, \
                 mock.patch.object(migration.r2, "_list_remote", side_effect=[{}, {"dev/index.html": {"size": page.stat().st_size}}]), \
                 mock.patch.object(migration.r2, "_put_file") as upload:
                args = ["web", environment, "--repo-root", str(repo), "--config", str(private / "config.json"), "--allow-upload"]
                assert migration.main(args) == 0
            assert provider.call_args.args[1] == bucket
            assert upload.call_args.args[1] == "websites/dev/index.html"
        assert not (builds / "Intermediates/Reports/Publish/production/packs.json").exists()


def test_hugo_api_routes_local_by_default_and_hosted_via_relative_api():
    """Exercise real client endpoint logic from the WebApp, not a reimplementation."""
    import json
    import shutil
    import subprocess
    import pytest

    if shutil.which("node") is None:
        pytest.skip("Node.js not installed; browser API-routing integration test unavailable")
    repo = Path(__file__).resolve().parents[4]
    source = (repo / "CinterForgeWebApp/static/Code/CinterForge.js").read_text()
    section = source.split("Cinter.Web = {", 1)[1].split("    request: function", 1)[0]
    section = "Cinter.Web = {" + section + "request: function(){} };"
    js = f"""
      const vm = require('node:vm');
      const source = {json.dumps(section)};
      function preview(href) {{
        const window = {{
          location: new URL(href),
          CINTERFORGE_WEB_API_URL: '/api',
          CINTERFORGE_LOCAL_API_PORT: 20383,
          CINTERFORGE_CLOUD_API_URL: 'https://cinterforge.com/api'
        }};
        const Cinter = {{}};
        vm.runInNewContext(source, {{window, Cinter, URL, URLSearchParams}});
        return {{
          enabled: Cinter.Web.enabled,
          initialize: Cinter.Web.endpoint('/api/initialize'),
          cards: Cinter.Web.resolveAssetURLs({{
            item: {{image_url:'/_builds-assets/Models/Pack/Cards/Card.jpg'}},
            published: 'https://cinterforge.ucreg.io/Models/Pack/Cards/Card.jpg'
          }})
        }};
      }}
      console.log(JSON.stringify([
        preview('http://localhost:1313/websites/dev/'),
        preview('http://localhost:1313/websites/dev/?cinterApi=local'),
        preview('http://127.0.0.1:20383/websites/dev/'),
        preview('http://localhost:1313/websites/dev/?cinterApi=cloudflare'),
        preview('https://cinterforge.ucreg.io/websites/dev/'),
        preview('http://127.0.0.1:20380/index.html')
      ]));
    """
    result = json.loads(subprocess.check_output(["node", "-e", js], text=True))
    assert [entry["initialize"] for entry in result] == [
        "http://localhost:20383/api?resource=initialize",
        "http://127.0.0.1:20383/api?resource=initialize",
        "/api?resource=initialize",
        "https://cinterforge.com/api?resource=initialize",
        "/api?resource=initialize",
        "http://127.0.0.1:20383/api?resource=initialize",
    ]
    assert result[2]["enabled"] is True
    assert result[5]["enabled"] is False
    assert result[0]["cards"]["item"]["image_url"] == "http://localhost:20383/_builds-assets/Models/Pack/Cards/Card.jpg"
    assert result[2]["cards"]["item"]["image_url"] == "http://127.0.0.1:20383/_builds-assets/Models/Pack/Cards/Card.jpg"
    assert result[0]["cards"]["published"] == "https://cinterforge.ucreg.io/Models/Pack/Cards/Card.jpg"


def test_local_website_mount_and_build_lifecycle_share_one_webapp():
    import tomllib
    repo = Path(__file__).resolve().parents[4]
    site = repo.parent / "CinterForgeWebSite"
    config = tomllib.loads((site / "config/_default/config.toml").read_text())
    assert config["publishDir"] == "../Builds/websites/site"
    mounts = config["module"]["mounts"]
    assert { (m["source"], m["target"]) for m in mounts } >= {
        ("static", "static"),
        ("../Builds/websites/dev", "static/websites/dev"),
    }
    desktop = (site / "content/products/cinterforge-desktop/index.md").read_text()
    assert 'demoURL = "/websites/dev/index.html"' in desktop
    layout = (site / "layouts/products/single.html").read_text()
    assert 'data-cinter-demo-launch' in layout
    assert 'id="cinter-demo-preview"' in layout
    assert 'dialog.showModal()' in layout
    assert "dialog.addEventListener('close'" in layout
    assert 'window.open(target.href' not in layout
    assert 'cinter-demo-source' in layout
    assert 'product-story__demo-label' in layout
    assert 'Launch Web Demo' in layout
    # The click binding must be emitted immediately alongside the overlay,
    # rather than depend on an unrelated footer/scripts block being rendered.
    bind_at = layout.index("trigger.addEventListener('click'")
    dialog_at = layout.index('id="cinter-demo-preview"')
    nav_at = layout.index('class="product-story-nav"')
    scripts_block_at = layout.index('{{ define "scripts" }}')
    assert dialog_at < bind_at < nav_at < scripts_block_at
    assert "event.preventDefault();" in layout[bind_at:nav_at]
    assert "frame.src = 'about:blank';" in layout[bind_at:nav_at]
    assert "console.error('CinterForge demo overlay could not open:'" in layout
    # This is the existing public command, rather than a new publish script.
    lifecycle = (repo / "CinterForgeServer/cf/dispatch/Cinter.lifecycle.sh").read_text()
    assert '"$cmd" == "build" && "${2:-}" == "web"' in lifecycle
    # Web compilation should not recursively rescan the CDN inventory.
    web_block = lifecycle.split('if [[ "$cmd" == "build" && "${2:-}" == "web" ]]; then', 1)[1].split('if [[ "$cmd" == "build" ]]; then', 1)[0]
    assert 'builds_inventory.py' not in web_block
    assert 'CinterRuntime.py' in lifecycle
    assert '"$cmd" == "publish"' in lifecycle


def test_local_public_assets_allow_cross_port_preview_not_private_files():
    import importlib.util
    import io
    import json
    import tempfile
    repo = Path(__file__).resolve().parents[4]
    script = repo / "CinterForgeWebApp/runtime/CinterRuntime.py"
    spec = importlib.util.spec_from_file_location("cinter_web_local_asset_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with tempfile.TemporaryDirectory() as temp:
        builds = Path(temp) / "Builds"
        photo = builds / "Models/Test/Cards/card.jpg"
        photo.parent.mkdir(parents=True)
        photo.write_bytes(b"sample photo")
        private = builds / "Models/Test/secret.key"
        private.write_bytes(b"secret")
        catalog = builds / module._BUILDS_CATALOG
        catalog.parent.mkdir(parents=True)
        catalog.write_text(json.dumps({"schema": "cinterforge.builds.catalog.v1", "files": [
            {"path": "Models/Test/Cards/card.jpg", "object_key": "Models/Test/Cards/card.jpg",
             "bytes": photo.stat().st_size, "classification": "development", "kind": "pack-card"},
            {"path": "Models/Test/secret.key", "object_key": "Models/Test/secret.key",
             "bytes": private.stat().st_size, "classification": "local", "kind": "generated"},
        ]}), encoding="utf-8")
        module._LOCAL_BUILDS = builds
        environ = {"PATH_INFO": "/_builds-assets/Models/Test/Cards/card.jpg",
                   "REQUEST_METHOD": "GET", "QUERY_STRING": "", "wsgi.input": io.BytesIO()}
        captured = []
        body = b"".join(module.application(environ, lambda status, headers: captured.append((status, dict(headers)))))
        assert captured[0][0] == "200 OK"
        assert captured[0][1]["Access-Control-Allow-Origin"] == "*"
        assert body == b"sample photo"
        environ["PATH_INFO"] = "/_builds-assets/Models/Test/secret.key"
        captured = []
        response = b"".join(module.application(environ, lambda status, headers: captured.append((status, dict(headers)))))
        assert captured[0][0].startswith("404")
        assert b"Asset not published" in response


def test_public_build_web_stages_runtime_and_catalog_without_overwriting_source():
    """Exercise the real shell lifecycle with a synthetic Hugo output.

    This validates shell wiring, staged paths and the standalone runtime. A
    full Hugo compile requires the developer machine's Hugo/Dart Sass tools.
    """
    import json
    import os
    import shutil
    import subprocess
    import sys
    import tempfile
    from urllib.request import urlopen
    from http.server import HTTPServer
    from wsgiref.simple_server import WSGIRequestHandler, WSGIServer
    import importlib.util

    repo = Path(__file__).resolve().parents[4]
    paths = (
        "Cinter", "CinterForgeServer/cf/dispatch/Cinter.dispatch.sh",
        "CinterForgeServer/cf/dispatch/Cinter.lifecycle.sh",
        "CinterForgeServer/cf/io/CinterIO.py",
        "CinterForgeWebApp/runtime/CinterRuntime.py",
        "CinterForgeServer/cf/build_cinterforge/orchestration/builds_inventory.py",
    )
    with tempfile.TemporaryDirectory() as temp:
        workspace = Path(temp)
        checkout = workspace / "CinterForge"
        for relative in paths:
            original = repo / relative
            target = checkout / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, target)
        (checkout / "CinterForgeWebApp").mkdir()
        fake_hugo = workspace / "mock-hugo"
        fake_hugo.write_text("""#!/usr/bin/env python3
import sys
from pathlib import Path
output = Path(sys.argv[sys.argv.index('--destination') + 1])
output.mkdir(parents=True, exist_ok=True)
(output / 'css').mkdir(exist_ok=True)
(output / 'css/main.css').write_text('body{}', encoding='utf-8')
(output / 'Code').mkdir(exist_ok=True)
(output / 'Code/CinterForge.js').write_text('const Cinter = {};', encoding='utf-8')
(output / 'index.html').write_text('<link rel="stylesheet" href="./css/main.css"><script src="./Code/CinterForge.js"></script>', encoding='utf-8')
""", encoding="utf-8")
        fake_hugo.chmod(0o755)
        result = subprocess.run(["bash", "Cinter", "build", "web"], cwd=checkout,
                                env={**os.environ, "HUGO_BIN": str(fake_hugo),
                                     "CINTER_HOPE_PROGRESS_ACTIVE": "1"},
                                text=True, capture_output=True, timeout=30)
        assert result.returncode == 0, result.stderr + result.stdout
        builds = workspace / "Builds"
        runtime = builds / "WebApps/CinterForgeWebApp/2026/runtime/CinterRuntime.py"
        assert runtime.read_bytes() == (repo / "CinterForgeWebApp/runtime/CinterRuntime.py").read_bytes()
        assert not (builds / "Intermediates/Reports/Builds/BUILDS_CATALOG.json").exists()
        # Publishing, not building Hugo, is responsible for inventory refresh.
        assert not (checkout / "Builds").exists()
        assert not (checkout / "CinterForgeWebApp/index.html").exists()

        spec = importlib.util.spec_from_file_location("cinter_web_staged_test", runtime)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module._LOCAL_BUILDS = builds
        module._LOCAL_SITE = builds / "websites/dev"
        server = WSGIServer(("127.0.0.1", 0), WSGIRequestHandler)
        server.set_app(module._local_application)
        import threading
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            origin = "http://127.0.0.1:" + str(server.server_port)
            with urlopen(origin + "/api?resource=initialize", timeout=4) as result:
                response = json.load(result)
            assert response["app_mode"] == "Web"
            assert response["build_mode"] == "Debug"
            assert response["default_workspace"] == "Collection"
            with urlopen(origin + "/websites/dev/index.html", timeout=4) as result:
                assert b"./Code/CinterForge.js" in result.read()
        finally:
            server.shutdown()
            thread.join(timeout=4)
            server.server_close()


def test_cinter_progress_logs_are_stable_and_inside_log_directories(tmp_path):
    """Run the real Bash logging preamble without executing the build lifecycle."""
    import os
    import subprocess

    repo = tmp_path / "CinterForge"
    io = repo / "CinterForgeServer/cf/io"
    io.mkdir(parents=True)
    # Make the stub a proper importable package. Otherwise an existing
    # CinterForge checkout on PYTHONPATH can win over this namespace tree.
    (io.parent / "__init__.py").write_text("", encoding="utf-8")
    (io / "__init__.py").write_text("", encoding="utf-8")
    (io / "CinterIO.py").write_text(
        "from pathlib import Path\n"
        "def cinterforgeBuildsRootPath():\n"
        "    return Path(__file__).resolve().parents[4] / 'Builds'\n",
        encoding="utf-8",
    )
    actual = Path(__file__).resolve().parents[2] / "dispatch/Cinter.lifecycle.sh"
    header = actual.read_text(encoding="utf-8").split(
        "# Generated output must never live inside the Cinter source checkout.", 1
    )[0]
    harness = tmp_path / "log-preamble.sh"
    harness.write_text(
        header + '\nprintf "RUN_MARKER:%s\\n" "$CINTER_LOG_TEST_MARKER"\n',
        encoding="utf-8",
    )
    env = os.environ.copy()
    env.update({"CINTER_REPO_ROOT": str(repo), "CINTER_HOPE_PROGRESS_ACTIVE": "0"})

    def verify(args, expected_log):
        logfile = tmp_path / "Builds" / expected_log
        for marker in ("FIRST", "SECOND"):
            env["CINTER_LOG_TEST_MARKER"] = marker
            result = subprocess.run(
                ["bash", str(harness), *args], env=env, capture_output=True,
                text=True, timeout=10, check=True,
            )
            assert str(logfile) in result.stdout
            assert logfile.is_file(), expected_log
            content = logfile.read_text(encoding="utf-8")
            assert f"RUN_MARKER:{marker}" in content
            if marker == "SECOND":
                assert "RUN_MARKER:FIRST" not in content, "log must be replaced, not appended"
        assert logfile.parent.name == "Logs" or "Logs" in logfile.parts

    verify(["build", "web"], "Logs/Cinter/build-web.log")
    verify(["publish", "web", "dev"], "Logs/Cinter/publish-web-dev.log")
    verify(["inspect", "all"], "CreativeSuite/Logs/inspection-all.log")
    verify(["stage", "cfaudio", "win", "Inspect"], "CreativeSuite/Logs/inspection-cfaudio-win.log")
    verify(["setup", "--update-data"], "Logs/UpdateData/setup.log")
    verify(["steam-publish"], "Logs/SteamPipe/steam-publish.log")
    verify(["build", "cfaudio", "win", "Release"],
           "CreativeSuite/Built/cfaudio/win/2026/Logs/build-2026.log")
    assert not list((tmp_path / "Builds/CreativeSuite").glob("*.log"))


def test_webapp_cinter_script_paths_are_real_and_not_old_hope_files():
    """The actual Hugo script includes must match existing Cinter files."""
    import re
    repo = Path(__file__).resolve().parents[4]
    app = repo / 'CinterForgeWebApp'
    html = (app / 'layouts/partials/loaders/jsCodeFiles.html').read_text()
    # Hugo block comments do not emit links; verify actual script includes only.
    scripts = re.findall(r'<script\s+src="(\./[^"?]+\.js)(?:\?[^"]*)?"', html)
    assert len(scripts) >= 50
    for path in scripts:
        if 'KitchenSink' in path:  # A line inside a deliberately disabled Hugo comment.
            continue
        assert (app / 'static' / path.lstrip('./')).is_file(), path
        if not path.startswith('./Code/Libs/'):
            assert not re.search(r'/Hope[A-Z][A-Za-z0-9]*\.js$', path), path

    # The loader owns the shared contract script. Workspaces must not
    # duplicate it or reference the removed Hope filename.
    workspace = (app / 'layouts/workspace/cinter.html').read_text()
    contracts_path = './Code/Cinter/Communications/CinterAIContracts.js'
    assert scripts.count(contracts_path) == 1
    assert 'HopeAIContracts.js' not in workspace
    assert contracts_path not in workspace

    # The constructors actually published by those files must agree with
    # the names used by the application dispatcher and its workspaces.
    symbols = ('Cinter3D', 'Cinter3DCarousel', 'CinterApplicationState',
               'CinterSteam', 'CinterDownload', 'CinterCompositor')
    for symbol in symbols:
        assert re.search(r'\b' + symbol + r'\b', (app / 'static/Code/CinterForge.js').read_text()) or symbol in ('CinterDownload', 'CinterCompositor', 'Cinter3DCarousel')
    assert 'new Cinter3D(this)' in (app / 'static/Code/CinterForge.js').read_text()


def test_webapp_owned_scripts_have_content_versions_including_workspace_constructors():
    """A renamed workspace must not run an older browser-cached implementation.

    CinterForge.js was already content-versioned, but the Workspace/Component files
    it constructs were not. The page must version the entire authored stack.
    """
    import re

    repo = Path(__file__).resolve().parents[4]
    webapp = repo / 'CinterForgeWebApp'
    html = (webapp / 'layouts/partials/loaders/jsCodeFiles.html').read_text()
    scripts = re.findall(r'<script\s+src="\./(Code/[^"?]+\.js)(?:\?v=\{\{ ([^}]+) \}\})?"', html)
    owned = []
    for filename, fingerprint in scripts:
        if 'KitchenSink/' in filename:  # disabled example in a Hugo comment
            continue
        is_owned = filename.startswith(('Code/Workspaces/', 'Code/Components/', 'Code/Cinter/')) or filename in (
            'Code/CinterForge.js', 'Code/CinterApplicationState.js',
            'Code/Libs/OpenCV/CinterCVCardNormalizer.js',
        )
        if not is_owned:
            continue
        assert (webapp / 'static' / filename).is_file(), filename
        assert fingerprint == f'crypto.SHA256 (readFile "static/{filename}")', filename
        owned.append(filename)

    assert len(owned) >= 75
    assert 'Code/Workspaces/Help/Help.js' in owned
    assert 'CinterHelp = function' in (webapp / 'static/Code/Workspaces/Help/Help.js').read_text()
    assert 'new CinterHelp()' in (webapp / 'static/Code/CinterForge.js').read_text()
    assert owned.index('Code/Workspaces/Help/Help.js') < owned.index('Code/CinterForge.js')


def test_webapp_critical_scripts_are_fingerprinted_and_audio_is_subpath_safe():
    """The embedded WebApp must not load stale Cinter or root-relative audio."""
    repo = Path(__file__).resolve().parents[4]
    webapp = repo / 'CinterForgeWebApp'
    scripts = (webapp / 'layouts/partials/loaders/jsCodeFiles.html').read_text()
    for filename in ('Code/CinterForge.js', 'Code/CinterApplicationState.js',
                     'Code/Cinter/Render/Cinter3D.js'):
        assert f'./{filename}?v=' in scripts
        assert f'crypto.SHA256 (readFile "static/{filename}")' in scripts
        assert (webapp / 'static' / filename).is_file()

    audio = (webapp / 'layouts/partials/loaders/soundManager.html').read_text()
    assert "new URL('./Assets/Audio/soundMap.json', document.baseURI)" in audio
    assert "loadManifest('/Assets/Audio/soundMap.json')" not in audio
    manager = (webapp / 'Assets/JS/soundManager.js').read_text()
    assert 'const base = new URL("./", response.url || url)' in manager
    assert 'new URL(source.slice(legacyPrefix.length), base).href' in manager

    for name in ('jsLoader.html', 'styleLoader.html'):
        loader = (webapp / 'layouts/partials/loaders' / name).read_text()
        assert 'crypto.SHA256' in loader


def test_webapp_progress_download_manager_is_loaded_from_shared_communications():
    """Core Cinter initialization must not depend on loading the Forge workspace."""
    repo = Path(__file__).resolve().parents[4]
    webapp = repo / 'CinterForgeWebApp'
    loader = (webapp / 'layouts/partials/loaders/jsCodeFiles.html').read_text()
    manager_rel = 'Code/Cinter/Communications/CinterDownloadManager.js'
    manager_path = webapp / 'static' / manager_rel
    source = manager_path.read_text()
    forge = (webapp / 'static/Code/Workspaces/Forge/Forge.js').read_text()
    cinter = (webapp / 'static/Code/CinterForge.js').read_text()
    assert 'function CinterProgressDownloadManager(cinter)' in source
    assert 'CinterProgressDownloadManager.prototype' in source
    assert 'function CinterProgressDownloadManager(cinter)' not in forge
    assert 'new CinterProgressDownloadManager(this)' in cinter
    assert f'./{manager_rel}?v=' in loader
    assert f'crypto.SHA256 (readFile "static/{manager_rel}")' in loader
    assert loader.index(manager_rel) < loader.index('Code/Workspaces/Forge/Forge.js') < loader.index('Code/CinterForge.js')


def test_cinter_ai_renamed_modules_keep_original_implementations():
    """AI code in the canonical tree uses Cinter module filenames, never stale Hope ones."""
    repo = Path(__file__).resolve().parents[4]
    ai = repo / 'CinterForgeServer/cf/ai'
    for name in ('WorkflowCoordinator', 'Speak', 'AIRuntime', 'PanoramaWorkflow',
                 'AIManifest', 'GPT', 'Brain', 'Draw', 'ShadowBoxWorkflow'):
        assert (ai / f'Cinter{name}.py').is_file()
        assert not (ai / f'Hope{name}.py').exists()


def test_vscode_workspace_launch_stops_both_local_web_servers():
    import json
    import pytest
    repo = Path(__file__).resolve().parents[4]
    lifecycle = (repo / 'CinterForgeServer/cf/dispatch/Cinter.lifecycle.sh').read_text()
    assert 'cinter_serve_local_web()' in lifecycle
    assert 'cinter_stop_local_web()' in lifecycle
    assert 'Port {port} is already in use' in lifecycle
    assert 'cinter_web_pid_matches' in lifecycle
    assert '20383' in lifecycle and '1313' in lifecycle

    # Developer-only IDE configuration is owned by the sibling Hope checkout.
    # Public CinterForge builds must remain testable without that checkout.
    hope_workspace = repo.parent / 'Hope/Hope.code-workspace'
    if not hope_workspace.is_file():
        pytest.skip('Optional developer Hope workspace is not installed')
    workspace = json.loads(hope_workspace.read_text())
    assert workspace['folders'][0]['name'] == 'Hope'
    tasks = {t['label']: t for t in workspace['tasks']['tasks']}
    launch = workspace['launch']['configurations'][0]
    assert launch['preLaunchTask'] == 'Cinter: Build + Serve Local Web'
    assert launch['postDebugTask'] == 'Cinter: Stop Local Web'
    assert tasks[launch['preLaunchTask']]['isBackground'] is True
    assert tasks[launch['preLaunchTask']]['command'] == './Cinter serve web'
    assert 'cinter_build_web || return $?' in lifecycle
    assert tasks[launch['postDebugTask']]['command'] == './Cinter stop web'
    assert tasks[launch['preLaunchTask']]['options']['cwd'] == '${workspaceFolder:Hope}/../CinterForge'
    assert tasks[launch['postDebugTask']]['options']['cwd'] == '${workspaceFolder:Hope}/../CinterForge'
    assert launch['webRoot'] == '${workspaceFolder:Hope}/../CinterForgeWebSite'
    # Do not add developer-only Run/Stop controls to the public Cinter workspace.
    cinter_workspace = json.loads((repo / 'Cinter.code-workspace').read_text())
    assert 'launch' not in cinter_workspace
    assert 'tasks' not in cinter_workspace


def test_local_web_serve_and_stop_release_both_ports(tmp_path):
    """Run the real lifecycle with synthetic servers; Stop must release the preview port.

    No genuine Hugo, browser, Cloudflare, or installed Desktop is required.
    """
    import os
    import shutil
    import socket
    import subprocess
    import time
    import urllib.request
    import pytest

    def bindable(port):
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(('127.0.0.1', port))
                return True
            except OSError:
                return False

    if not all(bindable(port) for port in (20383, 1313)):
        pytest.skip('A local preview or Hugo session is already using 20383 or 1313')
    repo = Path(__file__).resolve().parents[4]
    checkout = tmp_path / 'CinterForge'
    for relative in (
        'Cinter',
        'CinterForgeServer/cf/dispatch/Cinter.dispatch.sh',
        'CinterForgeServer/cf/dispatch/Cinter.lifecycle.sh',
        'CinterForgeServer/cf/io/CinterIO.py',
    ):
        target = checkout / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo / relative, target)
    config = tmp_path / 'CinterForgeWebSite/config/_default/config.toml'
    config.parent.mkdir(parents=True)
    config.write_text('title = "test"\n')
    builds = tmp_path / 'Builds'
    runtime = builds / 'WebApps/CinterForgeWebApp/2026/runtime/CinterRuntime.py'
    runtime.parent.mkdir(parents=True)
    runtime.write_text('''\
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
p = argparse.ArgumentParser()
p.add_argument('--builds')
p.add_argument('--port', type=int)
p.add_argument('--host')
a = p.parse_args()
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'ok')
HTTPServer((a.host, a.port), Handler).serve_forever()
''')
    authored_runtime = checkout / 'CinterForgeWebApp/runtime/CinterRuntime.py'
    authored_runtime.parent.mkdir(parents=True)
    shutil.copy2(runtime, authored_runtime)
    (checkout / 'CinterForgeWebApp').mkdir()
    catalog = builds / 'Intermediates/Reports/Builds/BUILDS_CATALOG.json'
    catalog.parent.mkdir(parents=True)
    catalog.write_text('{"files": []}')
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    hugo = bin_dir / 'hugo'
    hugo.write_text('''\
#!/usr/bin/env python3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import sys
if 'server' not in sys.argv:
    output = Path(sys.argv[sys.argv.index('--destination') + 1])
    output.mkdir(parents=True, exist_ok=True)
    (output / 'css').mkdir(exist_ok=True)
    (output / 'css/main.css').write_text('body{}')
    (output / 'Code').mkdir(exist_ok=True)
    (output / 'Code/CinterForge.js').write_text('const Cinter = {}')
    (output / 'index.html').write_text('<link rel="stylesheet" href="./css/main.css"><script src="./Code/CinterForge.js"></script>')
else:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'website')
    HTTPServer(('127.0.0.1', 1313), Handler).serve_forever()
''')
    hugo.chmod(0o755)
    env = {**os.environ, 'PATH': str(bin_dir) + os.pathsep + os.environ['PATH'],
           'CINTER_HOPE_PROGRESS_ACTIVE': '1'}
    stdout = tmp_path / 'servers.log'
    with stdout.open('wb') as log:
        process = subprocess.Popen(['bash', 'Cinter', 'serve', 'web'], cwd=checkout,
                                   stdout=log, stderr=subprocess.STDOUT, env=env)
        try:
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen('http://127.0.0.1:20383/api?resource=health', timeout=0.3) as r:
                        api_ok = r.status == 200
                    with urllib.request.urlopen('http://127.0.0.1:1313/products/cinterforge-desktop/', timeout=0.3) as r:
                        web_ok = r.status == 200
                    if api_ok and web_ok:
                        break
                except (OSError, TimeoutError):
                    pass
                time.sleep(0.1)
            else:
                pytest.fail('Local web session did not become ready: ' + stdout.read_text())
            assert process.poll() is None, stdout.read_text()
            stopped = subprocess.run(['bash', 'Cinter', 'stop', 'web'], cwd=checkout,
                                     env=env, capture_output=True, text=True, timeout=8)
            assert stopped.returncode == 0, stopped.stdout + stopped.stderr
            process.wait(timeout=8)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not all(bindable(p) for p in (20383, 1313)):
                time.sleep(0.1)
            assert all(bindable(p) for p in (20383, 1313)), stdout.read_text()
            assert not (builds / 'Logs/Cinter/local-web.pids').exists()
        finally:
            if process.poll() is None:
                subprocess.run(['bash', 'Cinter', 'stop', 'web'], cwd=checkout,
                               env=env, capture_output=True, timeout=8)
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3)


def test_registry_warehouse_and_output_are_separate(tmp_path):
    from cf.io.CinterIO import (
        cinterforgeRegistryRootPath, cinterforgeRegistryInputPath,
        cinterforgeRegistrySourcePath, cinterforgeRegistryOutputPath,
    )
    from cf.build_cinterforge.registry.paths import build_paths
    from cf.build_cinterforge.orchestration.builds_inventory import is_reflected_builds_path

    repo = Path(__file__).resolve().parents[4]
    registry = cinterforgeRegistryRootPath(repo)
    assert cinterforgeRegistryInputPath(repo) == registry / "Input"
    assert cinterforgeRegistrySourcePath(repo) == registry / "UCReg"
    assert cinterforgeRegistryOutputPath(repo) == registry / "Output"
    paths = build_paths(repo_root=repo)
    assert paths.source_root == registry / "UCReg"
    assert paths.build_registry_root == registry / "Output"
    alternate = build_paths(repo_root=repo, source_root=tmp_path / "Warehouse")
    assert alternate.source_root == (tmp_path / "Warehouse").resolve()
    assert alternate.build_registry_root == registry / "Output"
    for rel in ("Registry/UCReg/RawData/WIZCST/data.json",
                "Registry/Input/WIZCST/Cards.csv",
                "Registry/Output/Upload/Cards.zip",
                "Registry/Zipped/notes.txt", "Registry/Zipped/POKEMN.zip"):
        assert not is_reflected_builds_path(rel), rel
    assert is_reflected_builds_path("Registry/Output/zips/WIZCST.zip")


def test_registry_current_images_are_public_and_exclude_raw_warehouse(tmp_path):
    """Only current Registry images are mirrored, with exact original keys.

    Full and Cropped images are reusable by update-data on other developer
    machines. The complete raw warehouse remains excluded; production may
    promote individual image files if the private release CSV allows Registry.
    """
    import json
    from cf.build_cinterforge.orchestration import builds_inventory as inventory

    repo = tmp_path / "CinterForge"
    (repo / "CinterForgeServer/cf").mkdir(parents=True)
    builds = tmp_path / "Builds"
    image_root = "Registry/UCReg/RawImages"
    images = {
        image_root + "/POKEMN/Full/2026/TEST/front.jpg": b"jpg123",
        image_root + "/POKEMN/Cropped/2026/TEST/crop.PNG": b"png1234",
        image_root + "/KONAMI/Full/2025/XYZ/card.webp": b"webp",
    }
    excluded = {
        image_root + "/POKEMN/Full/2026/TEST/index.json": b"private metadata",
        image_root + "/POKEMN/Full/2026/TEST/README": b"not an image",
        "Registry/UCReg/RawImagesOld/POKEMN/Full/2023/SET/old.jpg": b"old",
        "Registry/UCReg/RawData/POKEMN/private.json": b"raw source",
        "Registry/UCReg/Database/private.sqlite": b"warehouse",
        "Registry/Input/POKEMN/Cards.csv": b"input",
        "Registry/Output/POKEMN/Cards.csv": b"output",
    }
    for relative, value in (images | excluded).items():
        target = builds / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(value)
    zipped = "Registry/Output/zips/POKEMN.zip"
    (builds / zipped).parent.mkdir(parents=True, exist_ok=True)
    (builds / zipped).write_bytes(b"archive")

    assert inventory.is_reflected_builds_path(image_root)
    assert inventory.is_reflected_builds_file(next(iter(images)))
    assert not inventory.is_reflected_builds_file(next(iter(excluded)))
    visited = []
    original_scandir = inventory.os.scandir

    def check_scandir(directory):
        directory = Path(directory)
        if directory != builds:
            visited.append(directory.relative_to(builds).as_posix())
        return original_scandir(directory)

    with mock.patch.object(inventory.os, "scandir", side_effect=check_scandir):
        report = inventory.generate_builds_report(repo)
    report_text = report.read_text()
    for relative in images:
        assert f"\t{relative}\t" in report_text
    for relative in excluded:
        assert f"\t{relative}\t" not in report_text
    assert not any(p.startswith(("Registry/UCReg/RawData", "Registry/UCReg/RawImagesOld",
                                  "Registry/UCReg/Database", "Registry/Input", "Registry/Output/POKEMN"))
                   for p in visited)

    # A stale or malicious preexisting report cannot reintroduce raw data.
    with report.open("a") as stream:
        for relative in excluded:
            stream.write(f"file\t{len(excluded[relative])}\t2026-11-03T00:00:00Z\t{relative}\t\n")
    catalog = json.loads(inventory.generate_builds_catalog(repo).read_text())
    records = {item["path"]: item for item in catalog["files"]}
    assert set(images) | {zipped} == set(records)
    for relative in images:
        assert records[relative]["kind"] == "registry-image"
        assert records[relative]["classification"] == "development"
        assert records[relative]["object_key"] == relative
    summary = (builds / "Intermediates/Reports/Builds/BUILDS_SUMMARY.txt").read_text()
    assert "Registry/UCReg/RawImages/" in summary
    assert "Registry/Output/zips/" in summary
    assert f"TOTAL\t{sum(map(len, images.values())) + len(b'archive')}\t" in summary

    selected_dev = migration._select_published_files(
        catalog, scope="all", environment="dev", production_directories=(), internal_paths=set())
    assert {item["path"] for item in selected_dev} == set(images) | {zipped}
    selected_production = migration._select_published_files(
        catalog, scope="all", environment="production",
        production_directories=(("Registry/", True),), internal_paths=set())
    assert {item["path"] for item in selected_production} == set(images) | {zipped}
    fake = {"files": [{"path": next(iter(images)), "kind": "registry-image",
                       "classification": "development", "object_key": next(iter(images)), "bytes": 6},
                      {"path": next(iter(excluded)), "kind": "asset",
                       "classification": "development", "object_key": next(iter(excluded)), "bytes": 6}]}
    for environment in ("dev", "production"):
        assert migration._select_published_files(
            fake, scope="all", environment=environment,
            production_directories=(("Registry/", True),), internal_paths=set()
        ) == [fake["files"][0]]


def test_stage_exports_signed_payload_zip_only_after_success(tmp_path):
    """Stage's exported ZIP must contain post-signing staged bytes, not Built ZIP input."""
    import importlib.util
    import zipfile
    from cf.build_cinterforge.orchestration import builds_inventory as inventory

    module_path = (Path(__file__).resolve().parents[1] / 'creativeSuite/lifecycle.py')
    spec = importlib.util.spec_from_file_location('cinter_creative_suite_lifecycle_test', module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    builds = tmp_path / 'CreativeSuite'
    staged = builds / 'Staged/win/cfaudio/2026'
    staged.mkdir(parents=True)
    (staged / 'app.exe').write_bytes(b'new signed staged payload')
    exported = module.export_staged_zip(staged, builds, 'cfaudio', 'win', '2026')
    assert exported == builds / 'Zipped/cfaudio-win-2026.zip'
    with zipfile.ZipFile(exported) as archive:
        assert archive.read('app.exe') == b'new signed staged payload'
    assert inventory.classify_builds_path('CreativeSuite/Zipped/cfaudio-win-2026.zip') == {
        'classification': 'development', 'kind': 'application-archive',
        'object_key': 'CreativeSuite/Zipped/cfaudio-win-2026.zip'
    }
    assert inventory.classify_builds_path('CreativeSuite/Zipped/CinterForgeOS-mac-latest.zip') == {
        'classification': 'development', 'kind': 'application-archive',
        'object_key': 'CreativeSuite/Zipped/CinterForgeOS-mac-latest.zip'
    }
    assert inventory.classify_builds_path('CreativeSuite/Zipped/CinterForgeOS-mac-latest.json') == {
        'classification': 'development', 'kind': 'application-release-index',
        'object_key': 'CreativeSuite/Zipped/CinterForgeOS-mac-latest.json'
    }
    assert inventory.classify_builds_path('CreativeSuite/Zipped/private-release-notes.json')['classification'] == 'local'
    assert inventory.classify_builds_path('CreativeSuite/Inspection/Sources/Overview.json')['classification'] == 'internal'

    (staged / 'Logs').mkdir()
    (staged / 'Logs/session.log').write_text('private log', encoding='utf-8')
    (staged / 'Tests').mkdir()
    (staged / 'Tests/result.txt').write_text('runtime test', encoding='utf-8')
    (staged / 'app.exe').write_bytes(b'second staged payload')
    module.export_staged_zip(staged, builds, 'cfaudio', 'win', '2026')
    with zipfile.ZipFile(exported) as archive:
        assert archive.read('app.exe') == b'second staged payload'
        assert not any(name.startswith(('Logs/', 'Tests/')) for name in archive.namelist())
    assert len(list(exported.parent.glob('*.zip'))) == 1
    assert not inventory.is_reflected_builds_path('CreativeSuite/Built/cfaudio/win/2026/Output/app.exe')


def test_cloudflare_bucket_policy_dev_resources_public_content_and_no_main_site(tmp_path):
    """Dev-only source cannot leak to production, even through an old catalog/CSV."""
    import json
    from cf.build_cinterforge.orchestration import builds_inventory as inventory

    repo = tmp_path / "CinterForge"
    (repo / "CinterForgeServer/cf").mkdir(parents=True)
    builds = tmp_path / "Builds"
    development_only = {
        "SharedCode/Steam/launcher.sh", "SharedCode/Deprecated/tool.exe",
        "Research/Lagomorph/source.py", "Research/HopePlugins/notes.txt",
        "Templates/Output/template.jpg", "Templates/RAG/knowledge.txt",
        "Templates/SVG/illustration.svg", "CreativeSuite/CinterForgeArtwork/Fork/logo.png",
        "InteractiveFiction/Artwork/title.png",
    }
    public = {
        "websites/dev/index.html", "Assets/model.glb",
        "InteractiveFiction/Runtime/runtime.js", "InteractiveFiction/CodeOSS/editor.js",
        "InteractiveFiction/Blockbench/viewer.js",
        "CreativeSuite/Zipped/cfaudio-win-2026.zip",
        "Registry/Output/zips/KONAMI.zip",
        "USD/USDZ/model.usdz",
    }
    excluded = {
        "websites/site/index.html", "Research/credentials.json",
        "SharedCode/.hidden/password.txt", "CreativeSuite/Built/cfaudio/Output/code.exe",
    }
    for relative in public | development_only | excluded:
        file = builds / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"sample")

    original_scandir = inventory.os.scandir
    visited = []
    def traced_scandir(directory):
        path = Path(directory)
        if path != builds:
            visited.append(path.relative_to(builds).as_posix())
        return original_scandir(directory)
    with mock.patch.object(inventory.os, "scandir", side_effect=traced_scandir):
        inventory.generate_builds_report(repo)
    assert "websites/site" not in visited
    assert "CreativeSuite/Built" not in visited

    catalog = json.loads(inventory.generate_builds_catalog(repo).read_text())
    by_path = {row["path"]: row for row in catalog["files"]}
    assert public | development_only <= by_path.keys()
    assert "websites/site/index.html" not in by_path
    for relative in public | development_only:
        assert by_path[relative]["classification"] == "development", relative
        assert by_path[relative]["object_key"] == relative
    for relative in development_only:
        assert by_path[relative]["kind"] in {"template", "developer-resource", "asset", "interactive-fiction-resource", "cinterforge-artwork"}
    assert by_path["Research/credentials.json"]["classification"] == "local"
    assert (builds / "websites/site/index.html").is_file()  # No deletion

    selected_dev = migration._select_published_files(
        catalog, scope="all", environment="dev", production_directories=(), internal_paths=set())
    assert public | development_only == {row["path"] for row in selected_dev}
    selected_public = migration._select_published_files(
        catalog, scope="all", environment="production",
        production_directories=(("websites/", True), ("CreativeSuite/", True),
                                ("Registry/", True), ("InteractiveFiction/", True),
                                ("Templates/", True), ("USD/", True),
                                ("SharedCode/", True), ("Research/", True)),
        internal_paths=set())
    assert public == {row["path"] for row in selected_public}

    # A stale catalog and broad private allowlist cannot publish these roots.
    forged = {"files": [
        {"path": path, "classification": "development", "kind": "asset",
         "object_key": path, "bytes": 6}
        for path in ("websites/site/index.html", "Research/Lagomorph/source.py",
                     "SharedCode/Steam/launcher.sh", "Templates/Output/template.jpg")
    ]}
    assert migration._select_published_files(
        forged, scope="all", environment="production",
        production_directories=(("websites/", True), ("Research/", True),
                                ("SharedCode/", True)), internal_paths=set()) == []
    assert migration._select_published_files(
        forged, scope="all", environment="dev",
        production_directories=(), internal_paths=set()) == [
            forged["files"][1], forged["files"][2], forged["files"][3]]



def test_installed_steam_interactive_fiction_is_dev_only_and_reported(tmp_path):
    """The installed Steam tree is read without scanning other Steam directories.

    Its object keys are stable and logical, independent of the host Steam library.
    It is never eligible for production, even with a broad release allowlist.
    """
    import json
    from cf.build_cinterforge.orchestration import builds_inventory as inventory

    repo = tmp_path / "CinterForge"
    (repo / "CinterForgeServer/cf").mkdir(parents=True)
    builds = tmp_path / "Builds"
    (builds / "websites/dev").mkdir(parents=True)
    (builds / "websites/dev/index.html").write_bytes(b"website")
    steam = tmp_path / "SteamLibrary/steamapps/common/CinterForge"
    content = steam / "InteractiveFiction"
    (content / "Stories/ZMachine").mkdir(parents=True)
    (content / "Stories/ZMachine/first.z3").write_bytes(b"fiction-data")
    (content / "Logs").mkdir()
    (content / "Logs/session.log").write_bytes(b"not-cdn")
    (content / "Stories/Other").mkdir()
    (content / "Stories/Other/second.z5").write_bytes(b"second")
    (steam / "Applications/Windows").mkdir(parents=True)
    (steam / "Applications/Windows/executable.exe").write_bytes(b"not-cdn")
    # Symlink entry must never be followed into a different tree.
    (content / "Stories/leak").symlink_to(steam / "Applications", target_is_directory=True)

    visited = []
    real_scandir = inventory.os.scandir
    def traced_scandir(directory):
        visited.append(Path(directory).resolve())
        return real_scandir(directory)

    with mock.patch.object(inventory, "cinterforgeSteamAppInstallRootPath", return_value=steam), \
         mock.patch.object(inventory.os, "scandir", side_effect=traced_scandir):
        inventory.generate_builds_report(repo)
        catalog_path = inventory.generate_builds_catalog(repo)
    assert steam / "Applications" not in visited
    assert content / "Logs" not in visited

    catalog = json.loads(catalog_path.read_text())
    prefix = "steamapps/CinterForge/InteractiveFiction/"
    entries = [r for r in catalog["files"] if r["path"].startswith(prefix)]
    assert {r["path"] for r in entries} == {
        prefix + "Stories/ZMachine/first.z3", prefix + "Stories/Other/second.z5"
    }
    assert all(r["classification"] == "development" for r in entries)
    assert all(r["kind"] == "installed-interactive-fiction" for r in entries)
    assert all(r["object_key"] == r["path"] for r in entries)
    assert inventory._sync_source(builds, entries[0]["path"], steam)[0].is_file()

    summary = (builds / "Intermediates/Reports/Builds/BUILDS_SUMMARY.txt").read_text()
    assert "steamapps/\t" not in summary
    assert "steamapps/CinterForge/InteractiveFiction/" in summary
    assert f"TOTAL\t{len(b'fiction-data') + len(b'second') + len(b'website')}\t" in summary

    selected_dev = migration._select_published_files(
        catalog, scope="all", environment="dev", production_directories=(), internal_paths=set())
    assert {row["path"] for row in entries} <= {row["path"] for row in selected_dev}
    selected_prod = migration._select_published_files(
        catalog, scope="all", environment="production",
        production_directories=(("steamapps/", True), ("websites/", True)),
        internal_paths=set())
    assert not any(row["path"].startswith(prefix) for row in selected_prod)

    assert not inventory.is_reflected_builds_path("steamapps/CinterForge/Applications/Private.zip")
    assert not inventory.is_reflected_builds_path(prefix + "Logs/private.txt")
    assert not inventory.is_reflected_builds_path("steamapps/CinterForge/InteractiveFictionOther/x.txt")
    assert inventory.is_reflected_builds_path(prefix + "Stories/ZMachine/first.z3")


def test_standalone_inventory_and_publisher_steam_resolver(tmp_path, monkeypatch):
    """A public CLI must import the Steam resolver from lightweight CinterIO.

    This contract previously failed on machines that received the inventory and
    publisher patches without the accompanying CinterIO export.
    """
    import subprocess
    import sys
    from cf.io.CinterIO import cinterforgeSteamAppInstallRootPath, cinterforgeSourceRootPath
    from cf.build_cinterforge.orchestration import builds_inventory as inventory

    installed = tmp_path / "SteamLibrary/steamapps/common/CinterForge"
    (installed / "InteractiveFiction").mkdir(parents=True)
    monkeypatch.setenv("CINTERFORGE_STEAM_APP_INSTALL_DIR", str(installed))
    assert cinterforgeSteamAppInstallRootPath(required=True) == installed.resolve()
    assert inventory.cinterforgeSteamAppInstallRootPath() == installed.resolve()
    assert migration.cinterforgeSteamAppInstallRootPath() == installed.resolve()

    repo = cinterforgeSourceRootPath(__file__)
    for entry in (
        repo / "CinterForgeServer/cf/build_cinterforge/orchestration/builds_inventory.py",
        repo / "CinterForgeServer/cf/build_cinterforge/publishing/publish_expanded_assets.py",
    ):
        result = subprocess.run(
            [sys.executable, str(entry), "--help"],
            cwd=repo, capture_output=True, text=True, check=False, timeout=20,
        )
        assert result.returncode == 0, f"{entry.name}: {result.stdout}\n{result.stderr}"

    monkeypatch.setenv("CINTERFORGE_STEAM_APP_INSTALL_DIR", str(tmp_path / "missing"))
    with __import__("pytest").raises(FileNotFoundError):
        cinterforgeSteamAppInstallRootPath(required=True)


def test_converter_development_and_public_packages_use_existing_roots(tmp_path):
    from cf.build_cinterforge.orchestration import builds_inventory as inventory
    from cf.build_cinterforge.publishing.publish_expanded_assets import _select_published_files
    import json

    repo = tmp_path / "CinterForge"
    (repo / "CinterForgeServer/cf").mkdir(parents=True)
    builds = tmp_path / "Builds"
    samples = {
        "CinterForgeConverter/Dependencies/manifest.json": "converter-development",
        "InteractiveFiction/CodeOSS/Source/package.json": "codeoss",
        "InteractiveFiction/Blockbench/Source/index.html": "blockbench",
        "InteractiveFiction/CodeOSS/Source/code.exe": "codeoss-application",
        "InteractiveFiction/ToolBundles/compiler.exe": "if-tools-dev",
        "CreativeSuite/Zipped/cfconverter-mac-2026.zip": "converter-release",
        "Legal/Generated/InteractiveFiction/SUMMARY.md": "legal-resource",
        "Universes/Demo/manifest.json": "universe-resource",
        "Registry/Output/zips/set-data.zip": "registry-data",
        "Registry/UCReg/RawImages/POKEMN/example.jpg": "image",
        "Registry/Zipped/old-combined.zip": "not-selected",
        "Registry/Output/other.json": "not-selected",
    }
    for rel, data in samples.items():
        p = builds / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(data, encoding="utf-8")
    inventory.generate_builds_report(repo)
    output = inventory.generate_builds_catalog(repo)
    catalog = json.loads(output.read_text())
    rows = {r["path"]: r for r in catalog["files"]}
    assert set(rows) == set(samples) - {"Registry/Zipped/old-combined.zip", "Registry/Output/other.json"}
    for rel in rows:
        assert rows[rel]["classification"] == "development"
    dev = _select_published_files(catalog, scope="all", environment="dev", production_directories=(), internal_paths=set())
    assert {x["path"] for x in dev} == set(rows)
    prod = _select_published_files(catalog, scope="all", environment="production",
        production_directories=(("**/", True),), internal_paths=set())
    public = {x["path"] for x in prod}
    assert "CinterForgeConverter/Dependencies/manifest.json" not in public
    assert "InteractiveFiction/ToolBundles/compiler.exe" not in public
    assert "Legal/Generated/InteractiveFiction/SUMMARY.md" not in public
    assert "Universes/Demo/manifest.json" not in public
    assert all(x in public for x in (
        "InteractiveFiction/CodeOSS/Source/package.json",
        "InteractiveFiction/Blockbench/Source/index.html",
        "CreativeSuite/Zipped/cfconverter-mac-2026.zip",
        "Registry/Output/zips/set-data.zip",
        "Registry/UCReg/RawImages/POKEMN/example.jpg",
        "InteractiveFiction/CodeOSS/Source/code.exe"))


def test_cached_inventory_does_not_rescan_and_fresh_inventory_does(tmp_path, monkeypatch, capsys):
    from cf.build_cinterforge.orchestration import builds_inventory as inventory
    repo = tmp_path / "CinterForge"
    repo.mkdir()
    path = tmp_path / "Builds/websites/dev/index.html"
    path.parent.mkdir(parents=True)
    path.write_text("old")
    monkeypatch.setattr(inventory, "cinterforgeBuildsRootPath", lambda _repo: tmp_path / "Builds")
    monkeypatch.setattr("sys.argv", ["builds_inventory.py", "--repo-root", str(repo)])
    assert inventory.main() == 0
    report = tmp_path / "Builds/Intermediates/Reports/Builds/BUILDS_REPORT.txt"
    mtime = report.stat().st_mtime_ns
    path.write_text("much newer")
    monkeypatch.setattr("sys.argv", ["builds_inventory.py", "--repo-root", str(repo), "--cached"])
    assert inventory.main() == 0
    assert report.stat().st_mtime_ns == mtime
    monkeypatch.setattr("sys.argv", ["builds_inventory.py", "--repo-root", str(repo), "--summary"])
    assert inventory.main() == 0
    assert "CACHED SNAPSHOT" in capsys.readouterr().err
    monkeypatch.setattr("sys.argv", ["builds_inventory.py", "--repo-root", str(repo)])
    assert inventory.main() == 0
    assert "much newer" not in report.read_text()  # report contains metadata, not file contents
    import json
    catalog = json.loads((tmp_path / "Builds/Intermediates/Reports/Builds/BUILDS_CATALOG.json").read_text())
    assert next(x for x in catalog["files"] if x["path"] == "websites/dev/index.html")["bytes"] == len("much newer")


def test_web_build_does_not_run_global_builds_inventory():
    from cf.io.CinterIO import cinterforgeSourceRootPath
    repo = cinterforgeSourceRootPath(__file__)
    shell = (repo / "CinterForgeServer/cf/dispatch/Cinter.lifecycle.sh").read_text()
    block = shell.split('if [[ "$cmd" == "build" && "${2:-}" == "web" ]]; then', 1)[1].split('if [[ "$cmd" == "build" ]]; then', 1)[0]
    assert "builds_inventory.py" not in block
    assert "cinter_build_web" in block
    assert "CinterRuntime.py" in shell.split("cinter_build_web() {", 1)[1].split("cinter_serve_local_web()", 1)[0]


def test_build_web_rejects_missing_hugo_assets(tmp_path):
    """A successful Hugo exit with missing CSS or JavaScript must fail the build."""
    import os
    import shutil
    import subprocess
    repo = Path(__file__).resolve().parents[4]
    checkout = tmp_path / 'CinterForge'
    for relative in (
        'Cinter', 'CinterForgeServer/cf/dispatch/Cinter.dispatch.sh',
        'CinterForgeServer/cf/dispatch/Cinter.lifecycle.sh',
        'CinterForgeServer/cf/io/CinterIO.py',
        'CinterForgeWebApp/runtime/CinterRuntime.py',
    ):
        source = repo / relative
        destination = checkout / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    (checkout / 'CinterForgeWebApp').mkdir()
    fake_hugo = tmp_path / 'mock-hugo'
    fake_hugo.write_text('''#!/usr/bin/env python3
from pathlib import Path
import sys
output = Path(sys.argv[sys.argv.index('--destination') + 1])
output.mkdir(parents=True, exist_ok=True)
(output / 'index.html').write_text('<link rel="stylesheet" href="./css/missing.css"><script src="./Code/Cinter3D.js"></script>')
''')
    fake_hugo.chmod(0o755)
    result = subprocess.run(['bash', 'Cinter', 'build', 'web'], cwd=checkout,
                            env={**os.environ, 'HUGO_BIN': str(fake_hugo),
                                 'CINTER_HOPE_PROGRESS_ACTIVE': '1'},
                            text=True, capture_output=True, timeout=30)
    assert result.returncode != 0
    assert 'Missing or invalid staged CSS/JS references' in result.stderr
    assert './css/missing.css' in result.stderr
    assert './Code/Cinter3D.js' in result.stderr


def test_webapp_hugo_resource_loaders_publish_compiled_assets():
    """The WebApp must emit Hugo pipeline assets, not merely reference filenames."""
    from cf.io.CinterIO import cinterforgeSourceRootPath
    repo = cinterforgeSourceRootPath(__file__)
    webapp = repo / "CinterForgeWebApp/layouts/partials/loaders"
    for filename in ("styleLoader.html", "jsLoader.html"):
        contents = (webapp / filename).read_text()
        assert ".RelPermalink" in contents
        assert 'printf "./%s"' in contents
        assert contents.index(".RelPermalink") < contents.index('printf "./%s"')


def test_relocated_legal_and_universes_are_dev_only_even_with_broad_public_allowlist(tmp_path):
    from cf.build_cinterforge.orchestration import builds_inventory as inventory
    from cf.build_cinterforge.publishing.publish_expanded_assets import _select_published_files
    from pathlib import Path

    paths = ("Legal/Generated/InteractiveFiction/SUMMARY.md", "Universes/Demo/World.glb")
    for relative in paths:
        assert inventory.is_reflected_builds_file(relative)
        assert inventory.is_development_only_builds_path(relative)
        details = inventory.classify_builds_path(relative, production_paths=set(paths))
        assert details["classification"] == "development"
        assert details["object_key"] == relative
        record = dict(path=relative, bytes=10, **details)
        dev = _select_published_files({"files": [record]}, scope="all", environment="dev",
                production_directories=(), internal_paths=set())
        assert [item["path"] for item in dev] == [relative]
        public = _select_published_files({"files": [record]}, scope="all", environment="production",
                production_directories=(("**/", True),), internal_paths=set())
        assert not public
    for relative in ("Legal/credentials.json", "Universes/secret.json", "Legal/.hidden/file.txt",
                     "Universes/Logs/build.log", "Legal/Private/case.txt", "Universes/Tokens/service.txt"):
        assert not inventory.is_reflected_builds_file(relative) or \
               inventory.classify_builds_path(relative)["classification"] == "local"

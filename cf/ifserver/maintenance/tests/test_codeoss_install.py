from __future__ import annotations

import base64
import hashlib
import re
import json
from pathlib import Path

from cinter.ifserver.maintenance.install import codeoss_install as ci


def _fake_built_source(root: Path) -> Path:
    source = root / "Source"
    bootstrap = source / "src" / "vs" / "workbench" / "browser" / "web.main.ts"
    bootstrap.parent.mkdir(parents=True, exist_ok=True)
    bootstrap.write_text(
        "import { IFileService } from '../../platform/files/common/files.js';\n"
        "import { Event } from '../../base/common/event.js';\n"
        "export interface IBrowserMainWorkbench {}\n"
        "function fake(serviceCollection: any, fileService: any) {\n"
        "\t\tserviceCollection.set(IFileService, fileService);\n"
        "}\n", encoding="utf-8"
    )
    scanner = source / "src" / "vs" / "workbench" / "services" / "extensionManagement" / "browser" / "builtinExtensionsScannerService.ts"
    scanner.parent.mkdir(parents=True, exist_ok=True)
    scanner.write_text(
        "function fake(mainWindow: any) {\n"
        "\t\t\t\tthis.builtinExtensionsPromises = bundledExtensions.map(async e => { return e; });\n"
        "}\n", encoding="utf-8"
    )
    main_thread = source / "src" / "vs" / "workbench" / "api" / "browser" / "mainThreadExtensionService.ts"
    main_thread.parent.mkdir(parents=True, exist_ok=True)
    main_thread.write_text(
        "import { VSBuffer } from '../../../base/common/buffer.js';\n"
        "import { INotificationService } from '../../../platform/notification/common/notification.js';\n"
        "class Fake {\n"
        "\tconstructor(\n"
        "\t\t@INotificationService private readonly _notificationService: INotificationService,\n"
        "\t) {}\n"
        "\tasync $asBrowserUri(uri: UriComponents): Promise<UriComponents> {\n"
        "\t\treturn FileAccess.uriToBrowserUri(URI.revive(uri));\n"
        "\t}\n"
        "}\n", encoding="utf-8"
    )
    protocol = source / "src" / "vs" / "workbench" / "api" / "common" / "extHost.protocol.ts"
    protocol.parent.mkdir(parents=True, exist_ok=True)
    protocol.write_text(
        "interface MainThreadExtensionServiceShape {\n"
        "\t$asBrowserUri(uri: UriComponents): Promise<UriComponents>;\n"
        "}\n", encoding="utf-8"
    )
    worker_service = source / "src" / "vs" / "workbench" / "api" / "worker" / "extHostExtensionService.ts"
    worker_service.parent.mkdir(parents=True, exist_ok=True)
    worker_service.write_text(
        "async function fake(module: URI, extensionId: string | undefined) {\n"
        "\t\t// First resolve the extension entry point URI to something we can load using `fetch`\n"
        "\t\t// This needs to be done on the main thread due to a potential `resourceUriProvider` (workbench api)\n"
        "\t\t// which is only available in the main thread\n"
        "\t\tconst browserUri = URI.revive(await this._mainThreadExtensionsProxy.$asBrowserUri(module));\n"
        "\t\tconst response = await fetch(browserUri.toString(true));\n"
        "\t\tif (extensionId) {\n"
        "\t\t\tperformance.mark(`code/extHost/didFetchExtensionCode/${extensionId}`);\n"
        "\t\t}\n\n"
        "\t\tif (response.status !== 200) {\n"
        "\t\t\tthrow new Error(response.statusText);\n"
        "\t\t}\n\n"
        "\t\t// fetch JS sources as text and create a new function around it\n"
        "\t\tconst source = await response.text();\n"
        "}\n", encoding="utf-8"
    )
    workbench = source / "out-vscode-reh-web" / "vs" / "code" / "browser" / "workbench"
    workbench.mkdir(parents=True, exist_ok=True)
    workbench.joinpath("workbench.html").write_text(
        '<html><head><link rel="stylesheet" href="{{WORKBENCH_WEB_BASE_URL}}/out/vs/code/browser/workbench/workbench.css"></head>'
        '<body><meta id="vscode-workbench-web-configuration" data-settings="{{WORKBENCH_WEB_CONFIGURATION}}">'
        '<meta id="vscode-workbench-web-base-url" data-settings="{{WORKBENCH_WEB_BASE_URL}}">'
        "<script>const baseUrl = new URL(document.getElementById('vscode-workbench-web-base-url').getAttribute('data-settings'), window.location.origin).toString();\n\t\tglobalThis._VSCODE_FILE_ROOT = baseUrl + '/out/';</script>"
        '<script type="module" src="{{WORKBENCH_NLS_FALLBACK_URL}}"></script>'
        '<script type="module" src="{{WORKBENCH_WEB_BASE_URL}}/out/vs/code/browser/workbench/workbench.js"></script></body></html>\n',
        encoding="utf-8",
    )
    workbench.joinpath("workbench.js").write_text(
        '    const workerRunnerUrl = this.getWorkerUrl(descriptor);\n    const workerUrlWithNls = getWorkerBootstrapUrl(descriptor.label, workerRunnerUrl, this._getWorkerLoadingFailedErrorMessage(descriptor));\n    try {\n      const worker = createBlobWorker(workerUrlWithNls, { name: descriptor.label, type: "module" });\n      return whenESMWorkerReady(worker).finally(() => URL.revokeObjectURL(workerUrlWithNls));\n    } catch (error) {\n      URL.revokeObjectURL(workerUrlWithNls);\n      throw error;\n    }\n',
        encoding="utf-8",
    )
    iframe = source / "out-vscode-reh-web" / "vs/workbench/services/extensions/worker/webWorkerExtensionHostIframe.html"
    iframe.parent.mkdir(parents=True, exist_ok=True)
    iframe.write_text("<meta http-equiv=\"Content-Security-Policy\" content=\"script-src 'self' 'sha256-stale=';\"><script>\n\t\t\tconst worker = new Worker(URL.createObjectURL(blob), { name, type: 'module' });\n</script>\n", encoding="utf-8")
    workbench.joinpath("workbench.css").write_text("body {}\n", encoding="utf-8")
    (source / "out-vscode-reh-web" / "nls.messages.js").write_text("export {};\n", encoding="utf-8")
    (source / "resources").mkdir(exist_ok=True)
    (source / "resources" / "server").mkdir(exist_ok=True)
    (source / "resources" / "server" / "favicon.ico").write_bytes(b"ico")
    authored_extension = source / "extensions" / "json"
    authored_extension.mkdir(parents=True, exist_ok=True)
    (authored_extension / "language-configuration.json").write_text("{}\n", encoding="utf-8")
    built_extension = source / ".build" / "extensions" / "json"
    built_extension.mkdir(parents=True, exist_ok=True)
    (built_extension / "package.json").write_text(
        json.dumps({"browser": "./dist/browser/extension.js", "categories": ["Programming Languages"]}) + "\n", encoding="utf-8"
    )
    browser = built_extension / "dist" / "browser"
    browser.mkdir(parents=True, exist_ok=True)
    (browser / "extension.js").write_text("export {};\n", encoding="utf-8")
    (built_extension / "node_modules" / "junk").mkdir(parents=True, exist_ok=True)
    for name, browser_rel in (
        ("github-authentication", "./dist/browser/extension.js"),
        ("emmet", "./dist/browser/emmetBrowserMain"),
        ("merge-conflict", "./dist/browser/mergeConflictMain"),
    ):
        authored = source / "extensions" / name
        authored.mkdir(parents=True, exist_ok=True)
        (authored / "package.json").write_text(
            json.dumps({"name": name, "publisher": "vscode", "browser": browser_rel, "scripts": {"compile-web": "build-browser"}}) + "\n",
            encoding="utf-8",
        )
        packaged = source / ".build" / "extensions" / name
        packaged.mkdir(parents=True, exist_ok=True)
        (packaged / "package.json").write_text(
            json.dumps({"name": name, "publisher": "vscode", "browser": browser_rel}) + "\n", encoding="utf-8"
        )
        entry = packaged / browser_rel
        entry = entry if entry.suffix else entry.with_suffix(".js")
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text("export {};\n", encoding="utf-8")
    textmate = source / "node_modules" / "vscode-textmate" / "release"
    textmate.mkdir(parents=True, exist_ok=True)
    (textmate / "main.js").write_text("// textmate\n", encoding="utf-8")
    oniguruma = source / "node_modules" / "vscode-oniguruma" / "release"
    oniguruma.mkdir(parents=True, exist_ok=True)
    (oniguruma / "main.js").write_text("// oniguruma\n", encoding="utf-8")
    (oniguruma / "onig.wasm").write_bytes(b"wasm")
    for name, text in (("LICENSE.txt", "MIT\n"), ("ThirdPartyNotices.txt", "notices\n"), ("product.json", "{}\n")):
        (source / name).write_text(text, encoding="utf-8")
    return source


def test_stage_web_keeps_complete_runtime_metadata_and_extension_runtime_dependencies(tmp_path):
    source = _fake_built_source(tmp_path)
    web = tmp_path / "Web"
    ci._stage_web(source, web)
    assert (web / "out" / "vs" / "code" / "browser" / "workbench" / "workbench.html").is_file()
    assert (web / "resources" / "server" / "favicon.ico").is_file()
    assert (web / "extensions" / "json" / "package.json").is_file()
    assert (web / "extensions" / "json" / "language-configuration.json").is_file()
    assert (web / "extensions" / "json" / "node_modules" / "junk").is_dir()
    assert (web / "LICENSE.txt").read_text() == "MIT\n"
    assert (web / "ThirdPartyNotices.txt").is_file()
    assert (web / "node_modules" / "vscode-textmate" / "release" / "main.js").is_file()
    assert (web / "node_modules" / "vscode-oniguruma" / "release" / "main.js").is_file()
    assert (web / "node_modules" / "vscode-oniguruma" / "release" / "onig.wasm").is_file()




def test_static_workbench_is_origin_independent_for_http_and_file_consumers(tmp_path):
    source = _fake_built_source(tmp_path)
    web = tmp_path / "Web"
    ci._stage_web(source, web)
    workbench = web / "out" / "vs" / "code" / "browser" / "workbench" / "workbench.html"
    text = workbench.read_text(encoding="utf-8")
    # The packaged product must not require the authoring server's /codeoss mount.
    assert 'href="../../../../../out/vs/code/browser/workbench/workbench.css"' in text
    assert 'src="../../../../../out/nls.messages.js"' in text
    assert 'src="../../../../../out/vs/code/browser/workbench/workbench.js"' in text
    assert '/codeoss/' not in text
    assert '../../../../../extensions/cinterforge-if' in text
    assert "window.location.href).toString().replace(/\\/$/, '')" in text
    assert "window.location.origin).toString()" not in text
    assert "globalThis._VSCODE_FILE_ROOT = baseUrl + '/out/'" in text
    worker_text = (web / "out/vs/code/browser/workbench/workbench.js").read_text(encoding="utf-8")
    iframe_text = (web / "out/vs/workbench/services/extensions/worker/webWorkerExtensionHostIframe.html").read_text(encoding="utf-8")
    assert 'globalThis.location?.protocol === "file:"' in worker_text
    assert worker_text.index('globalThis.location?.protocol === "file:"') < worker_text.index('const workerUrlWithNls = getWorkerBootstrapUrl')
    assert "globalThis.location?.protocol === 'file:'" in ci.CINTERFORGE_PROVIDER_SOURCE
    assert "cinterforge-code-request" in ci.CINTERFORGE_PROVIDER_SOURCE
    assert "fetch('/code/command'" in ci.CINTERFORGE_PROVIDER_SOURCE
    assert 'const worker = createBlobWorker(workerUrlWithNls' in worker_text
    assert "location.protocol === 'file:'" in iframe_text
    assert "new Worker(URL.createObjectURL(blob)" in iframe_text
    inline = re.search(r"<script>(.*?)</script>", iframe_text, flags=re.DOTALL)
    assert inline is not None
    digest = base64.b64encode(hashlib.sha256(inline.group(1).encode('utf-8')).digest()).decode('ascii')
    assert f"'sha256-{digest}'" in iframe_text
    # Safari file:// URLs can expose a double-leading-slash pathname to the URI-component bootstrap.
    # Code-OSS rejects {authority:"", path:"//..."}; normalize only redundant leading slashes.
    assert 'id="vscode-workbench-builtin-extensions"' in text
    assert '&quot;extensionPath&quot;:&quot;cinterforge-if&quot;' in text
    assert '&quot;extensionPath&quot;:&quot;github-authentication&quot;' not in text
    assert '&quot;extensionPath&quot;:&quot;emmet&quot;' not in text
    assert '&quot;extensionPath&quot;:&quot;merge-conflict&quot;' not in text
    assert 'c.additionalBuiltinExtensions=[]' in text
    ci.validate_codeoss_web(web)


def test_missing_codeoss_runtime_never_builds_on_consumer(tmp_path, monkeypatch):
    repo = tmp_path / "CinterForge"
    repo.mkdir()
    monkeypatch.setattr(ci, "_sync_checkout", lambda *a, **k: (_ for _ in ()).throw(AssertionError("consumer invoked git")))
    monkeypatch.setattr(ci, "_build_web", lambda *a, **k: (_ for _ in ()).throw(AssertionError("consumer invoked npm")))
    try:
        ci.ensure_codeoss(repo, refresh=False)
    except RuntimeError as exc:
        assert "Packaged Code - OSS web runtime is missing" in str(exc)
    else:
        raise AssertionError("missing consumer runtime should fail instead of building")


def test_update_data_codeoss_path_builds_once_for_pinned_commit(tmp_path, monkeypatch):
    repo = tmp_path / "CinterForge"
    repo.mkdir()
    calls = []
    def fake_sync(source, *, refresh, ref):
        calls.append(("sync", refresh, ref))
        _fake_built_source(source.parent)
        return ci.CODEOSS_REF
    def fake_build(source):
        calls.append(("build", source))
    monkeypatch.setattr(ci, "_sync_checkout", fake_sync)
    monkeypatch.setattr(ci, "_build_web", fake_build)
    first = ci.ensure_codeoss(repo, refresh=True)
    assert first["commit"] == ci.CODEOSS_REF
    assert any(c[0] == "build" for c in calls)
    calls.clear()
    second = ci.ensure_codeoss(repo, refresh=True)
    assert second["commit"] == ci.CODEOSS_REF
    assert calls == [("sync", True, ci.CODEOSS_REF)]


def test_required_node_version_comes_from_upstream_nvmrc(tmp_path):
    source = tmp_path / "Source"
    source.mkdir()
    (source / ".nvmrc").write_text("24.18.0\n", encoding="utf-8")
    assert ci._required_node_version(source) == "24.18.0"


def test_pinned_node_reuses_cached_toolchain_without_system_node(tmp_path, monkeypatch):
    source = tmp_path / "Source"
    source.mkdir()
    (source / ".nvmrc").write_text("24.18.0\n", encoding="utf-8")
    monkeypatch.setattr(ci, "_node_dist_platform", lambda: ("darwin-arm64", "tar.gz", "bin/node"))
    install = tmp_path / "Toolchain" / "node-v24.18.0-darwin-arm64"
    node = install / "bin" / "node"
    npm_cli = install / "lib" / "node_modules" / "npm" / "bin" / "npm-cli.js"
    node.parent.mkdir(parents=True)
    npm_cli.parent.mkdir(parents=True)
    node.write_text("node\n", encoding="utf-8")
    npm_cli.write_text("npm\n", encoding="utf-8")
    actual_node, actual_npm, version = ci._ensure_pinned_node(source, tmp_path)
    assert actual_node == node
    assert actual_npm == npm_cli
    assert version == "24.18.0"


def test_build_web_uses_upstream_server_web_bundle(tmp_path, monkeypatch):
    source = tmp_path / "Source"
    source.mkdir()
    (source / "package.json").write_text("{}\n", encoding="utf-8")
    (source / "package-lock.json").write_text("{}\n", encoding="utf-8")
    next_builder = source / "build" / "next" / "index.ts"
    next_builder.parent.mkdir(parents=True)
    next_builder.write_text("// builder\n", encoding="utf-8")
    node = tmp_path / "node"
    npm_cli = tmp_path / "npm-cli.js"
    node.write_text("node\n", encoding="utf-8")
    npm_cli.write_text("npm\n", encoding="utf-8")
    commands = []
    monkeypatch.setattr(ci, "_ensure_pinned_node", lambda source, root: (node, npm_cli, "24.18.0"))
    def fake_run(args, **kwargs):
        commands.append(args)
        if args[-1] == "ci":
            codicon = source / "node_modules" / "@vscode" / "codicons" / "dist" / "codicon.ttf"
            codicon.parent.mkdir(parents=True, exist_ok=True)
            codicon.write_bytes(b"test-codicon")
        if "server-web" in args:
            generated = source / "out-vscode-reh-web"
            workbench = generated / "vs" / "code" / "browser" / "workbench"
            workbench.mkdir(parents=True, exist_ok=True)
            (workbench / "workbench.html").write_text("<html></html>\n", encoding="utf-8")
            (workbench / "workbench.js").write_text('const x = "ASCII";\n', encoding="utf-8")
            (generated / "nls.messages.js").write_text("export {};\n", encoding="utf-8")
        return ""
    monkeypatch.setattr(ci, "_run_checked", fake_run)
    ci._build_web(source)
    assert commands[0][-1] == "ci"
    assert commands[1] == [str(node), str(next_builder), "bundle", "--nls", "--target", "server-web", "--out", "out-vscode-reh-web"]
    assert commands[2][-3:] == ["run", "gulp", "compile-extensions-build"]
    assert len(commands) == 3
    assert (source / "src/vs/base/browser/ui/codicons/codicon/codicon.ttf").read_bytes() == b"test-codicon"


def test_stage_web_renders_static_consumer_workbench(tmp_path):
    source = _fake_built_source(tmp_path)
    web = tmp_path / "Web"
    ci._stage_web(source, web)
    workbench = web / "out" / "vs" / "code" / "browser" / "workbench" / "workbench.html"
    text = workbench.read_text(encoding="utf-8")
    assert "{{" not in text
    assert "../../../../../out/vs/code/browser/workbench/workbench.js" in text
    assert "../../../../../out/nls.messages.js" in text
    assert "cinterforge" in text

def test_ascii_escape_javascript_tree_removes_every_non_ascii_codepoint(tmp_path):
    generated = tmp_path / "out-vscode-reh-web"
    generated.mkdir()
    js = generated / "workbench.js"
    js.write_text('const dash = "\u2014"; const cafe = "caf\u00e9"; const emoji = "\U0001f600"; // \u2192\n', encoding="utf-8")
    untouched = generated / "readme.txt"
    untouched.write_text("Documentation \u2014 remains data.\n", encoding="utf-8")

    files_changed, chars_escaped = ci._ascii_escape_javascript_tree(generated)

    assert files_changed == 1
    assert chars_escaped == 4
    data = js.read_bytes()
    assert all(byte < 128 for byte in data)
    text = data.decode("ascii")
    assert "\\u2014" in text
    assert "caf\\u00e9" in text
    assert "\\ud83d\\ude00" in text
    assert "\\u2192" in text
    assert "\u2014" in untouched.read_text(encoding="utf-8")


def test_force_esbuild_ascii_output_patches_only_minifier_call(tmp_path):
    source = tmp_path / "Source"
    optimize = source / "build" / "lib" / "optimize.ts"
    optimize.parent.mkdir(parents=True)
    optimize.write_text(
        "esbuild.build({\n\t\t\\t\t\ttarget: [target],\n\t\t\\t\t\twrite: false,\n});\n",
        encoding="utf-8",
    )
    # Use the exact whitespace present in the pinned upstream source.
    optimize.write_text(
        "esbuild.build({\n\t\t\t\t\ttarget: [target],\n\t\t\t\t\twrite: false,\n});\n",
        encoding="utf-8",
    )
    ci._force_esbuild_ascii_output(source)
    patched = optimize.read_text(encoding="utf-8")
    assert "charset: 'ascii'" in patched
    assert patched.count("charset: 'ascii'") == 1
    ci._force_esbuild_ascii_output(source)
    assert optimize.read_text(encoding="utf-8").count("charset: 'ascii'") == 1


def test_audit_ascii_javascript_tree_rejects_non_ascii_minified_output(tmp_path):
    root = tmp_path / "out-vscode-reh-web"
    root.mkdir()
    (root / "good.js").write_text('const ok = "ascii";\n', encoding="ascii")
    ci._audit_ascii_javascript_tree(root, label="test")
    (root / "bad.js").write_text('const bad = "\u2014";\n', encoding="utf-8")
    try:
        ci._audit_ascii_javascript_tree(root, label="test")
    except RuntimeError as exc:
        assert "Non-ASCII JavaScript remains" in str(exc)
    else:
        raise AssertionError("non-ASCII minified JavaScript must fail")


def test_acceptance_host_installs_pinned_test_web_with_codeoss_node(tmp_path, monkeypatch):
    repo = tmp_path / "CinterForge"
    source = repo / "Builds" / "InteractiveFiction" / "CodeOSS" / "Source"
    source.mkdir(parents=True)
    node = tmp_path / "node"
    npm_cli = tmp_path / "npm-cli.js"
    node.write_text("node\n", encoding="utf-8")
    npm_cli.write_text("npm\n", encoding="utf-8")
    monkeypatch.setattr(ci, "_ensure_pinned_node", lambda source, root: (node, npm_cli, "24.18.0"))
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        prefix = Path(args[args.index("--prefix") + 1])
        package = prefix / "node_modules" / "@vscode" / "test-web"
        (package / "out" / "server").mkdir(parents=True)
        (package / "out" / "server" / "main.js").write_text("// server\n", encoding="utf-8")
        (package / "package.json").write_text(json.dumps({"version": ci.CODEOSS_TEST_WEB_VERSION}), encoding="utf-8")

    monkeypatch.setattr(ci, "_run_checked", fake_run)
    package, actual_node = ci.ensure_codeoss_test_web(repo)
    assert actual_node == node
    assert (package / "out" / "server" / "main.js").is_file()
    assert calls and f"@vscode/test-web@{ci.CODEOSS_TEST_WEB_VERSION}" in calls[0]
    calls.clear()
    package2, _ = ci.ensure_codeoss_test_web(repo)
    assert package2 == package
    assert calls == []


def test_stage_web_copies_root_node_modules_referenced_by_browser_output(tmp_path):
    source = _fake_built_source(tmp_path)
    js = source / "out-vscode-reh-web" / "vs" / "code" / "browser" / "workbench" / "runtime.js"
    js.write_text('const worker = "/node_modules/vscode-textmate/release/main.js";\n', encoding="utf-8")
    module = source / "node_modules" / "vscode-textmate"
    (module / "release").mkdir(parents=True, exist_ok=True)
    (module / "release" / "main.js").write_text("// textmate\n", encoding="utf-8")
    (module / "package.json").write_text('{"name":"vscode-textmate"}\n', encoding="utf-8")
    web = tmp_path / "Web"
    ci._stage_web(source, web)
    assert (web / "node_modules" / "vscode-textmate" / "release" / "main.js").is_file()


def test_referenced_root_node_modules_handles_scoped_packages(tmp_path):
    root = tmp_path / "out"
    root.mkdir()
    (root / "a.js").write_text(
        'a="/node_modules/@vscode/vscode-languagedetection/dist/lib/index.js";'
        'b="/node_modules/vscode-oniguruma/release/main.js";\n', encoding="utf-8")
    assert ci._referenced_root_node_modules(root) == {
        "@vscode/vscode-languagedetection", "vscode-oniguruma"
    }


def test_referenced_root_node_modules_does_not_consume_localized_json_payload(tmp_path):
    root = tmp_path / "out"
    root.mkdir()
    bad_prefix = "/node_modules/@types" + "'.\",\n  \"Specify_one_or_more\": \"localized text\""
    (root / "messages.json").write_text(
        bad_prefix + '\n/node_modules/vscode-textmate/release/main.js\n',
        encoding="utf-8",
    )
    assert ci._referenced_root_node_modules(root) == {"vscode-textmate"}


def test_stage_web_ignores_valid_looking_nonpackage_references(tmp_path):
    source = _fake_built_source(tmp_path)
    runtime = source / "out-vscode-reh-web" / "vs" / "code" / "browser" / "workbench" / "runtime.js"
    runtime.write_text(
        'real="/node_modules/vscode-textmate/release/main.js";\n'
        'example="/node_modules/my-module/index.js";\n'
        'short="/node_modules/yo/index.js";\n',
        encoding="utf-8",
    )
    module = source / "node_modules" / "vscode-textmate"
    (module / "release").mkdir(parents=True, exist_ok=True)
    (module / "release" / "main.js").write_text("// textmate\n", encoding="utf-8")
    (module / "package.json").write_text('{"name":"vscode-textmate"}\n', encoding="utf-8")

    web = tmp_path / "Web"
    ci._stage_web(source, web)

    assert (web / "node_modules" / "vscode-textmate" / "release" / "main.js").is_file()
    assert not (web / "node_modules" / "my-module").exists()
    assert not (web / "node_modules" / "yo").exists()


def test_stage_web_rejects_missing_compiled_browser_extension_entrypoint(tmp_path):
    source = _fake_built_source(tmp_path)
    (source / ".build" / "extensions" / "json" / "dist" / "browser" / "extension.js").unlink()
    try:
        ci._stage_web(source, tmp_path / "Web")
    except RuntimeError as exc:
        assert "browser extension entrypoints are missing" in str(exc)
        assert "json:./dist/browser/extension.js" in str(exc)
    else:
        raise AssertionError("staging must reject an extension manifest with a missing browser entrypoint")


def test_failed_staging_reuses_successful_compiled_products_on_retry(tmp_path, monkeypatch):
    repo = tmp_path / "CinterForge"
    repo.mkdir()
    calls = []

    def fake_sync(source, *, refresh, ref):
        _fake_built_source(source.parent)
        return ci.CODEOSS_REF

    def fake_build(source):
        calls.append("build")
        _fake_built_source(source.parent)
        ci._patch_cinterforge_bootstrap_provider(source)
        ci._patch_builtin_extension_scanner(source)
        ci._patch_file_onboarding_editor_detection(source)
        ci._patch_file_extension_module_loading(source)

    real_stage = ci._stage_web
    attempts = {"count": 0}

    def flaky_stage(source, web):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("synthetic staging failure")
        return real_stage(source, web)

    monkeypatch.setattr(ci, "_sync_checkout", fake_sync)
    monkeypatch.setattr(ci, "_build_web", fake_build)
    monkeypatch.setattr(ci, "_stage_web", flaky_stage)

    try:
        ci.ensure_codeoss(repo, refresh=True)
    except RuntimeError as exc:
        assert "synthetic staging failure" in str(exc)
    else:
        raise AssertionError("first staging attempt should fail")

    marker = repo / "Builds" / "InteractiveFiction" / "CodeOSS" / "compiled-products.json"
    assert marker.is_file()
    assert calls == ["build"]

    result = ci.ensure_codeoss(repo, refresh=True)
    assert result["commit"] == ci.CODEOSS_REF
    assert calls == ["build"], "retry must reuse compiled products instead of rebuilding"


def test_upgrade_rebuilds_same_commit_products_without_current_patch_cache(tmp_path, monkeypatch):
    repo = tmp_path / "CinterForge"
    repo.mkdir()
    root = repo / "Builds" / "InteractiveFiction" / "CodeOSS"
    source = _fake_built_source(root)
    web = root / "Web"
    ci._stage_web(source, web)
    (root / "codeoss.json").write_text(
        json.dumps({"schema": "older-schema", "commit": ci.CODEOSS_REF}) + "\n",
        encoding="utf-8",
    )
    calls = []
    monkeypatch.setattr(ci, "_sync_checkout", lambda *a, **k: ci.CODEOSS_REF)

    def fake_build(source):
        calls.append("build")
        _fake_built_source(source.parent)
        ci._patch_cinterforge_bootstrap_provider(source)

    monkeypatch.setattr(ci, "_build_web", fake_build)
    result = ci.ensure_codeoss(repo, refresh=True)
    assert result["commit"] == ci.CODEOSS_REF
    assert calls == ["build"], "same upstream commit must not adopt products lacking current integration cache"
    marker = json.loads((root / "compiled-products.json").read_text(encoding="utf-8"))
    assert marker["schema"] == ci.CODEOSS_BUILD_CACHE_SCHEMA
    assert marker["bootstrap_sha256"] == ci._patched_bootstrap_digest(source)

def test_compiled_cache_invalidates_when_builtin_scanner_patch_changes(tmp_path):
    root = tmp_path / "CodeOSS"
    source = _fake_built_source(root)
    commit = ci.CODEOSS_REF
    ci._record_build_cache(root, source, commit)
    assert ci._build_cache_matches(root, source, commit)

    scanner = source / "src/vs/workbench/services/extensionManagement/browser/builtinExtensionsScannerService.ts"
    scanner.parent.mkdir(parents=True, exist_ok=True)
    scanner.write_text(scanner.read_text(encoding="utf-8") + "\n// changed scanner input\n", encoding="utf-8")
    assert not ci._build_cache_matches(root, source, commit)


def test_stage_web_ignores_authored_extension_node_modules_and_broken_bin_symlinks(tmp_path):
    source = _fake_built_source(tmp_path)
    authored_modules = source / "extensions" / "node_modules"
    bin_dir = authored_modules / ".bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    (authored_modules / "build-only-package").mkdir()
    # Reproduce npm's authored-tree .bin layout with a dangling link. copytree's
    # default symlink-following behavior used to fail here with ENOENT on macOS.
    (bin_dir / "tsserver").symlink_to("../typescript/bin/tsserver")

    web = tmp_path / "Web"
    ci._stage_web(source, web)

    assert not (web / "extensions" / "node_modules" / "build-only-package").exists()
    assert not (web / "extensions" / "node_modules" / ".bin" / "tsserver").exists()
    assert (web / "extensions" / "json" / "language-configuration.json").is_file()
    assert (web / "extensions" / "json" / "dist" / "browser" / "extension.js").is_file()


def test_ensure_browser_extension_products_uses_upstream_packaging_task(tmp_path, monkeypatch):
    source = tmp_path / "Source"
    ext = source / "extensions" / "css-language-features"
    ext.mkdir(parents=True)
    (ext / "package.json").write_text(json.dumps({
        "browser": "./client/dist/browser/cssClientMain",
        "scripts": {"compile": "npx gulp compile-extension:css-language-features-client"},
    }), encoding="utf-8")
    node = tmp_path / "node"
    npm_cli = tmp_path / "npm-cli.js"
    node.write_text("node\n", encoding="utf-8")
    npm_cli.write_text("npm\n", encoding="utf-8")
    monkeypatch.setattr(ci, "_ensure_pinned_node", lambda source, root: (node, npm_cli, "24.18.0"))
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        if args[-3:] == ["run", "gulp", "compile-web"]:
            out = ext / "client" / "dist" / "browser"
            out.mkdir(parents=True)
            (out / "cssClientMain.js").write_text("export {};\n", encoding="utf-8")
        elif args[-3:] == ["run", "gulp", "compile-extensions-build"]:
            authored = ext / "client" / "dist" / "browser" / "cssClientMain.js"
            out = source / ".build" / "extensions" / "css-language-features" / "client" / "dist" / "browser"
            out.mkdir(parents=True)
            (out / "cssClientMain.js").write_bytes(authored.read_bytes())
        return ""

    monkeypatch.setattr(ci, "_run_checked", fake_run)
    assert ci._ensure_browser_extension_products(source) == 1
    assert calls == [
        [str(node), str(npm_cli), "run", "gulp", "compile-web"],
        [str(node), str(npm_cli), "run", "gulp", "compile-extensions-build"],
    ]
    calls.clear()
    assert ci._ensure_browser_extension_products(source) == 0
    assert calls == []


def test_ensure_browser_extension_products_does_not_require_uniform_package_script(tmp_path, monkeypatch):
    source = tmp_path / "Source"
    for name, browser, scripts in [
        ("git-base", "./dist/browser/extension.js", {"compile": "gulp compile-extension:git-base"}),
        ("search-result", "./dist/browser/extension", {"compile-web": "webpack"}),
        ("markdown-math", "./dist/browser/extension", {"compile": "npm run build-notebook"}),
    ]:
        ext = source / "extensions" / name
        ext.mkdir(parents=True)
        (ext / "package.json").write_text(json.dumps({"browser": browser, "scripts": scripts}), encoding="utf-8")
    node = tmp_path / "node"
    npm_cli = tmp_path / "npm-cli.js"
    node.write_text("node\n", encoding="utf-8")
    npm_cli.write_text("npm\n", encoding="utf-8")
    monkeypatch.setattr(ci, "_ensure_pinned_node", lambda source, root: (node, npm_cli, "24.18.0"))
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        for name, rel in ci._missing_packaged_browser_extensions(source):
            target = source / ".build" / "extensions" / name / rel
            if not target.suffix:
                target = target.with_suffix(".js")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("export {};\n", encoding="utf-8")
        return ""

    monkeypatch.setattr(ci, "_run_checked", fake_run)
    assert ci._ensure_browser_extension_products(source) == 3
    assert len(calls) == 2
    assert calls[0][-3:] == ["run", "gulp", "compile-web"]
    assert calls[1][-3:] == ["run", "gulp", "compile-extensions-build"]


def test_ensure_browser_extension_products_skips_test_resolver(tmp_path, monkeypatch):
    source = tmp_path / "Source"
    ext = source / "extensions" / "vscode-test-resolver"
    ext.mkdir(parents=True)
    (ext / "package.json").write_text(json.dumps({
        "browser": "./dist/browser/testResolverMain",
        "scripts": {"compile": "node node_modules/vscode/bin/compile"},
    }), encoding="utf-8")
    calls = []
    monkeypatch.setattr(ci, "_run_checked", lambda *args, **kwargs: calls.append((args, kwargs)))
    assert ci._ensure_browser_extension_products(source) == 0
    assert calls == []

def test_stage_web_excludes_test_resolver_from_production_runtime(tmp_path):
    source = _fake_built_source(tmp_path)
    test_ext = source / "extensions" / "vscode-test-resolver"
    test_ext.mkdir(parents=True, exist_ok=True)
    (test_ext / "package.json").write_text(json.dumps({
        "browser": "./dist/browser/testResolverMain"
    }), encoding="utf-8")
    compiled = source / ".build" / "extensions" / "vscode-test-resolver" / "dist" / "browser"
    compiled.mkdir(parents=True, exist_ok=True)
    (compiled / "testResolverMain.js").write_text("export {};", encoding="utf-8")
    web = tmp_path / "Web"
    ci._stage_web(source, web)
    assert not (web / "extensions" / "vscode-test-resolver").exists()


def test_ensure_extension_nls_files_fills_only_missing_catalogs(tmp_path):
    from cinter.ifserver.maintenance.install.codeoss_install import _ensure_extension_nls_files

    missing = tmp_path / "extensions" / "missing"
    existing = tmp_path / "extensions" / "existing"
    missing.mkdir(parents=True)
    existing.mkdir(parents=True)
    (missing / "package.json").write_text('{"name":"missing"}\n', encoding="utf-8")
    (existing / "package.json").write_text('{"name":"existing"}\n', encoding="utf-8")
    (existing / "package.nls.json").write_text('{"displayName":"Real"}\n', encoding="utf-8")

    assert _ensure_extension_nls_files(tmp_path) == 1
    assert (missing / "package.nls.json").read_text(encoding="utf-8") == "{}\n"
    assert (existing / "package.nls.json").read_text(encoding="utf-8") == '{"displayName":"Real"}\n'
    assert _ensure_extension_nls_files(tmp_path) == 0

def test_static_validator_rejects_unresolved_template_and_missing_resources(tmp_path):
    source = _fake_built_source(tmp_path)
    web = tmp_path / "Web"
    ci._stage_web(source, web)
    ci.validate_codeoss_web(web)
    workbench = web / "out/vs/code/browser/workbench/workbench.html"
    workbench.write_text(workbench.read_text(encoding="utf-8") + "{{BROKEN}}\n", encoding="utf-8")
    try:
        ci.validate_codeoss_web(web)
    except RuntimeError as exc:
        assert "unresolved template" in str(exc)
    else:
        raise AssertionError("unresolved template must fail static validation")


def test_static_workbench_uses_runtime_origin_not_localhost(tmp_path):
    source = _fake_built_source(tmp_path)
    web = tmp_path / "Web"
    ci._stage_web(source, web)
    text = (web / "out/vs/code/browser/workbench/workbench.html").read_text(encoding="utf-8")
    assert 'id="vscode-workbench-builtin-extensions"' in text
    assert 'c.additionalBuiltinExtensions=[]' in text
    assert '&quot;extensionPath&quot;:&quot;cinterforge-if&quot;' in text
    assert 'authority":"localhost' not in text


def test_static_validator_rejects_server_only_origin_bootstrap(tmp_path):
    source = _fake_built_source(tmp_path)
    web = tmp_path / "Web"
    ci._stage_web(source, web)
    workbench = web / "out/vs/code/browser/workbench/workbench.html"
    text = workbench.read_text(encoding="utf-8")
    text = text.replace("window.location.href", "window.location.origin", 1)
    workbench.write_text(text, encoding="utf-8")
    try:
        ci.validate_codeoss_web(web)
    except RuntimeError as exc:
        assert "server-only window.location.origin" in str(exc)
    else:
        raise AssertionError("server-only Code-OSS bootstrap must fail static validation")


def test_static_workbench_web_root_resolves_for_server_and_file_urls(tmp_path):
    from urllib.parse import urljoin

    source = _fake_built_source(tmp_path)
    web = tmp_path / "Web"
    ci._stage_web(source, web)
    text = (web / "out/vs/code/browser/workbench/workbench.html").read_text(encoding="utf-8")
    assert 'data-settings="../../../../.."' in text

    server_workbench = "http://127.0.0.1:19073/codeoss/out/vs/code/browser/workbench/workbench.html"
    file_workbench = "file:///Applications/CinterForge/CodeOSS/Web/out/vs/code/browser/workbench/workbench.html"
    assert urljoin(server_workbench, "../../../../..") == "http://127.0.0.1:19073/codeoss/"
    assert urljoin(file_workbench, "../../../../..") == "file:///Applications/CinterForge/CodeOSS/Web/"
    assert urljoin(server_workbench, "../../../../../extensions/theme-defaults/themes/dark_modern.json") == (
        "http://127.0.0.1:19073/codeoss/extensions/theme-defaults/themes/dark_modern.json"
    )
    assert urljoin(file_workbench, "../../../../../node_modules/vscode-oniguruma/release/onig.wasm") == (
        "file:///Applications/CinterForge/CodeOSS/Web/node_modules/vscode-oniguruma/release/onig.wasm"
    )


def test_static_workbench_grants_declared_builtin_api_proposals(tmp_path):
    source = _fake_built_source(tmp_path)
    manifest = source / "extensions" / "configuration-editing" / "package.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({
        "name": "configuration-editing",
        "publisher": "vscode",
        "enabledApiProposals": ["profileContentHandlers"],
    }), encoding="utf-8")
    compiled = source / ".build" / "extensions" / "configuration-editing"
    compiled.mkdir(parents=True, exist_ok=True)
    (compiled / "package.json").write_text(manifest.read_text(encoding="utf-8"), encoding="utf-8")
    web = tmp_path / "Web"
    ci._stage_web(source, web)
    text = (web / "out" / "vs" / "code" / "browser" / "workbench" / "workbench.html").read_text(encoding="utf-8")
    assert "extensionEnabledApiProposals" in text
    assert "vscode.configuration-editing" in text
    assert "profileContentHandlers" in text


def test_static_workbench_defaults_upstream_builtin_publisher_to_vscode(tmp_path):
    source = _fake_built_source(tmp_path)
    manifest = source / "extensions" / "configuration-editing" / "package.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({
        "name": "configuration-editing",
        "enabledApiProposals": ["profileContentHandlers"],
    }), encoding="utf-8")
    compiled = source / ".build" / "extensions" / "configuration-editing"
    compiled.mkdir(parents=True, exist_ok=True)
    (compiled / "package.json").write_text(manifest.read_text(encoding="utf-8"), encoding="utf-8")
    web = tmp_path / "Web"
    ci._stage_web(source, web)
    text = (web / "out/vs/code/browser/workbench/workbench.html").read_text(encoding="utf-8")
    assert "vscode.configuration-editing" in text
    assert "profileContentHandlers" in text


def test_unchanged_upstream_refreshes_stale_static_workbench_bootstrap(tmp_path, monkeypatch):
    repo = tmp_path / "CinterForge"
    repo.mkdir()
    root = repo / "Builds" / "InteractiveFiction" / "CodeOSS"
    source = _fake_built_source(root)
    web = root / "Web"

    # Simulate an older staged artifact whose bootstrap still advertises a
    # desktop-only extension. The current manifest/commit intentionally match,
    # so ensure_codeoss must repair this without rebuilding upstream.
    ci._patch_cinterforge_bootstrap_provider(source)
    ci._patch_builtin_extension_scanner(source)
    ci._patch_file_onboarding_editor_detection(source)
    ci._patch_file_extension_module_loading(source)
    ci._record_build_cache(root, source, ci.CODEOSS_REF)
    ci._stage_web(source, web)
    workbench = web / "out/vs/code/browser/workbench/workbench.html"
    stale = workbench.read_text(encoding="utf-8").replace(
        "</head>",
        '<script>window.__stale="/codeoss/extensions/git";</script></head>',
        1,
    )
    workbench.write_text(stale, encoding="utf-8")
    stale_only = web / "extensions" / "stale-kevin-only" / "leftover.js"
    stale_only.parent.mkdir(parents=True, exist_ok=True)
    stale_only.write_text("stale\n", encoding="utf-8")
    (root / "codeoss.json").write_text(json.dumps({
        "schema": ci.CODEOSS_SCHEMA,
        "commit": ci.CODEOSS_REF,
        "web": str(web),
    }), encoding="utf-8")

    monkeypatch.setattr(ci, "_sync_checkout", lambda *a, **k: ci.CODEOSS_REF)
    ci.ensure_codeoss(repo, refresh=True)

    repaired = workbench.read_text(encoding="utf-8")
    assert "window.__stale" not in repaired
    assert "/codeoss/extensions/git" not in repaired
    assert "/codeoss/extensions/json" not in repaired
    assert "../../../../../extensions/cinterforge-if" in repaired
    assert "{{" not in repaired
    assert not stale_only.exists(), "refresh must reconstruct Web, not overlay/reuse stale files"


def test_prune_static_web_runtime_removes_debug_build_and_desktop_extension_material(tmp_path):
    from cinter.ifserver.maintenance.install.codeoss_install import _prune_static_web_runtime

    web = tmp_path / "Web"
    (web / "out").mkdir(parents=True)
    (web / "out" / "workbench.js").write_text("runtime\n", encoding="utf-8")
    (web / "out" / "workbench.js.map").write_text("{}\n", encoding="utf-8")
    (web / ".DS_Store").write_bytes(b"junk")
    (web / "node_modules" / ".bin").mkdir(parents=True)
    (web / "node_modules" / ".bin" / "native-tool").write_bytes(b"native")
    (web / "extensions" / "node_modules" / "junk").mkdir(parents=True)
    (web / "extensions" / "node_modules" / "junk" / "index.js").write_text("junk", encoding="utf-8")

    desktop = web / "extensions" / "desktop-only"
    desktop.mkdir(parents=True)
    (desktop / "package.json").write_text(json.dumps({"name": "desktop-only", "main": "./main.js"}), encoding="utf-8")
    (desktop / "main.js").write_text("desktop", encoding="utf-8")

    browser = web / "extensions" / "browser-ok"
    browser.mkdir(parents=True)
    (browser / "package.json").write_text(json.dumps({"name": "browser-ok", "browser": "./browser.js", "categories": ["Programming Languages"]}), encoding="utf-8")
    (browser / "browser.js").write_text("browser", encoding="utf-8")
    (browser / "browser.js.map").write_text("{}", encoding="utf-8")

    declarative = web / "extensions" / "theme-ok"
    declarative.mkdir(parents=True)
    (declarative / "package.json").write_text(json.dumps({"name": "theme-ok", "contributes": {"themes": []}}), encoding="utf-8")

    result = _prune_static_web_runtime(web)

    assert (web / "out" / "workbench.js").is_file()
    assert not (web / "out" / "workbench.js.map").exists()
    assert not (web / ".DS_Store").exists()
    assert not (web / "node_modules" / ".bin").exists()
    assert not (web / "extensions" / "node_modules").exists()
    assert not desktop.exists()
    assert (browser / "browser.js").is_file()
    assert not (browser / "browser.js.map").exists()
    assert declarative.is_dir()
    assert result["maps"] == 2
    assert result["extensions"] == 1



def test_prune_static_web_runtime_removes_non_editor_web_surfaces_and_server_platform_products(tmp_path):
    from cinter.ifserver.maintenance.install.codeoss_install import _prune_static_web_runtime

    web = tmp_path / "Web"
    (web / "out" / "vs" / "workbench" / "api" / "node").mkdir(parents=True)
    (web / "out" / "vs" / "workbench" / "api" / "node" / "extensionHostProcess.js").write_text("node", encoding="utf-8")
    (web / "out" / "server-main.js").write_text("server", encoding="utf-8")
    (web / "out" / "browser.js").write_text("browser", encoding="utf-8")
    for platform_name in ("win32", "darwin", "linux"):
        (web / "resources" / platform_name).mkdir(parents=True)
        (web / "resources" / platform_name / "desktop.bin").write_bytes(b"desktop")
    (web / "resources" / "server").mkdir(parents=True)
    (web / "resources" / "server" / "favicon.ico").write_bytes(b"runtime")

    mermaid = web / "extensions" / "mermaid-markdown-features"
    mermaid.mkdir(parents=True)
    (mermaid / "package.json").write_text(json.dumps({"name": "mermaid-markdown-features", "browser": "./browser.js", "categories": ["Other"]}), encoding="utf-8")
    (mermaid / "browser.js").write_bytes(b"x" * 1024)

    language = web / "extensions" / "typescript-language-features"
    (language / "src").mkdir(parents=True)
    (language / "package.json").write_text(json.dumps({"name": "typescript-language-features", "browser": "./dist/browser.js", "categories": ["Programming Languages"]}), encoding="utf-8")
    (language / "dist").mkdir()
    (language / "dist" / "browser.js").write_text("runtime", encoding="utf-8")
    (language / "src" / "source.ts").write_text("source", encoding="utf-8")
    (language / "package-lock.json").write_text("{}", encoding="utf-8")

    _prune_static_web_runtime(web)

    assert (web / "out" / "browser.js").is_file()
    assert not (web / "out" / "server-main.js").exists()
    assert not (web / "out" / "vs" / "workbench" / "api" / "node").exists()
    assert all(not (web / "resources" / name).exists() for name in ("win32", "darwin", "linux"))
    assert (web / "resources" / "server" / "favicon.ico").is_file()
    assert not mermaid.exists()
    assert (language / "dist" / "browser.js").is_file()
    assert not (language / "src").exists()
    assert not (language / "package-lock.json").exists()

def test_runtime_copy_ignore_excludes_package_build_and_debug_material():
    from cinter.ifserver.maintenance.install.codeoss_install import _runtime_copy_ignore

    ignored = _runtime_copy_ignore("/tmp/package", [
        ".bin", ".git", ".github", "test", "tests", "src", "coverage",
        "runtime.js", "runtime.wasm", "runtime.js.map", ".DS_Store",
    ])
    assert {".bin", ".git", ".github", "test", "tests", "src", "coverage", "runtime.js.map", ".DS_Store"} <= ignored
    assert "runtime.js" not in ignored
    assert "runtime.wasm" not in ignored


def test_required_browser_extensions_are_hard_staging_gate(tmp_path):
    web = tmp_path / "Web"
    for name, browser in (
        ("github-authentication", "./dist/browser/extension.js"),
        ("emmet", "./dist/browser/emmetBrowserMain"),
        ("merge-conflict", "./dist/browser/mergeConflictMain"),
    ):
        ext = web / "extensions" / name
        ext.mkdir(parents=True)
        (ext / "package.json").write_text(json.dumps({"browser": browser}) + "\n", encoding="utf-8")
        target = ext / browser
        if target.suffix:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("export {};\n", encoding="utf-8")
        else:
            target.with_suffix(".js").parent.mkdir(parents=True, exist_ok=True)
            target.with_suffix(".js").write_text("export {};\n", encoding="utf-8")

    ci._validate_required_browser_extensions(web)
    (web / "extensions" / "emmet" / "dist" / "browser" / "emmetBrowserMain.js").unlink()
    try:
        ci._validate_required_browser_extensions(web)
    except RuntimeError as exc:
        assert "emmet:./dist/browser/emmetBrowserMain" in str(exc)
    else:
        raise AssertionError("staging must reject a missing required Emmet browser bundle")


def test_extension_repair_explicitly_builds_remaining_declared_compile_web(tmp_path, monkeypatch):
    source = tmp_path / "Source"
    specs = {
        "github-authentication": "./dist/browser/extension.js",
        "emmet": "./dist/browser/emmetBrowserMain",
        "merge-conflict": "./dist/browser/mergeConflictMain",
    }
    for name, browser in specs.items():
        ext = source / "extensions" / name
        ext.mkdir(parents=True)
        (ext / "package.json").write_text(
            json.dumps({"browser": browser, "scripts": {"compile-web": "build-browser"}}) + "\n",
            encoding="utf-8",
        )
    node = tmp_path / "node"
    npm_cli = tmp_path / "npm-cli.js"
    node.write_text("", encoding="utf-8")
    npm_cli.write_text("", encoding="utf-8")
    monkeypatch.setattr(ci, "_ensure_pinned_node", lambda *_: (node, npm_cli, "test"))
    calls = []

    def fake_run(args, *, cwd=None, timeout=3600, env=None):
        calls.append((list(args), Path(cwd) if cwd else None))
        if list(args)[-2:] == ["run", "compile-web"]:
            name = Path(cwd).name
            browser = specs[name]
            authored = source / "extensions" / name / browser
            target = authored if authored.suffix else authored.with_suffix(".js")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("export {};\n", encoding="utf-8")
        elif list(args)[-3:] == ["run", "gulp", "compile-extensions-build"]:
            for name, browser in specs.items():
                authored = source / "extensions" / name / browser
                authored = authored if authored.suffix else authored.with_suffix(".js")
                if not authored.is_file():
                    continue
                packaged = source / ".build" / "extensions" / name / browser
                packaged = packaged if packaged.suffix else packaged.with_suffix(".js")
                packaged.parent.mkdir(parents=True, exist_ok=True)
                packaged.write_text(authored.read_text(encoding="utf-8"), encoding="utf-8")

    monkeypatch.setattr(ci, "_run_checked", fake_run)
    assert ci._ensure_browser_extension_products(source) == 3
    explicit = [cwd.name for args, cwd in calls if args[-2:] == ["run", "compile-web"]]
    assert explicit == ["emmet", "github-authentication", "merge-conflict"]
    assert ci._missing_packaged_browser_extensions(source) == []



def test_file_worker_branch_precedes_blob_bootstrap(tmp_path):
    source = _fake_built_source(tmp_path)
    web = tmp_path / "Web"
    ci._stage_web(source, web)
    text = (web / "out/vs/code/browser/workbench/workbench.js").read_text(encoding="utf-8")
    branch = text.index('if (globalThis.location?.protocol === "file:")')
    blob = text.index('const workerUrlWithNls = getWorkerBootstrapUrl', branch)
    assert branch < blob
    between = text[branch:blob]
    assert 'getWorkerBootstrapUrl' not in between
    assert 'createBlobWorker' not in between




def test_file_extension_host_uses_static_nls_bootstrap(tmp_path):
    source = _fake_built_source(tmp_path)
    web = tmp_path / "Web"
    ci._stage_web(source, web)
    worker_dir = web / "out/vs/workbench/services/extensions/worker"
    iframe = (worker_dir / "webWorkerExtensionHostIframe.html").read_text(encoding="utf-8")
    bootstrap = (worker_dir / "cinterforgeFileExtensionHostWorker.js").read_text(encoding="utf-8")
    assert "location.protocol === 'file:'" in iframe
    assert "cinterforgeFileExtensionHostWorker.js" in iframe
    assert "new Worker(workerUrl" not in iframe
    assert "import '../../../../../nls.messages.js';" not in bootstrap
    assert "_VSCODE_NLS_MESSAGES" in bootstrap
    assert "globalThis._VSCODE_NLS_LANGUAGE = 'en';" in bootstrap
    assert "globalThis._VSCODE_FILE_ROOT = new URL('../../../../../', import.meta.url).href;" in bootstrap
    assert "await import('../../../api/worker/extensionHostWorkerMain.js');" in bootstrap




def test_packaged_cinterforge_extension_is_inlined_as_system_builtin_for_file_mode(tmp_path):
    source = _fake_built_source(tmp_path)
    ci._patch_builtin_extension_scanner(source)
    scanner = (source / 'src/vs/workbench/services/extensionManagement/browser/builtinExtensionsScannerService.ts').read_text(encoding='utf-8')
    assert 'CINTERFORGE_STATIC_BUILTIN_EXTENSIONS_V1' in scanner
    assert 'bundledExtensions.push(...JSON.parse(cinterForgeBuiltinSettings))' in scanner
    web = tmp_path / 'Web'
    ci._stage_web(source, web)
    text = (web / 'out/vs/code/browser/workbench/workbench.html').read_text(encoding='utf-8')
    assert 'id="vscode-workbench-builtin-extensions"' in text
    assert '&quot;extensionPath&quot;:&quot;cinterforge-if&quot;' in text
    assert '&quot;extensionPath&quot;:&quot;github-authentication&quot;' not in text
    assert '&quot;extensionPath&quot;:&quot;emmet&quot;' not in text
    assert '&quot;extensionPath&quot;:&quot;merge-conflict&quot;' not in text
    assert 'c.additionalBuiltinExtensions=[]' in text




def test_prune_static_web_runtime_retries_macos_enotempty(tmp_path, monkeypatch):
    import errno
    import shutil
    from cinter.ifserver.maintenance.install.codeoss_install import _prune_static_web_runtime

    web = tmp_path / "Web.staging"
    copilot = web / "extensions" / "copilot"
    copilot.mkdir(parents=True)
    (copilot / "package.json").write_text(
        json.dumps({"name": "copilot", "browser": "dist/extension.js", "categories": ["Other"]}),
        encoding="utf-8",
    )
    (copilot / "dist").mkdir()
    (copilot / "dist" / "extension.js").write_text("// generated", encoding="utf-8")

    real_rmtree = shutil.rmtree
    attempts = {"copilot": 0}

    def flaky_rmtree(path, *args, **kwargs):
        candidate = Path(path)
        if candidate == copilot and attempts["copilot"] == 0:
            attempts["copilot"] += 1
            raise OSError(errno.ENOTEMPTY, "Directory not empty", str(candidate))
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", flaky_rmtree)
    monkeypatch.setattr("cinter.ifserver.maintenance.install.codeoss_install.time.sleep", lambda _delay: None)

    result = _prune_static_web_runtime(web)
    assert attempts["copilot"] == 1
    assert result["extensions"] == 1
    assert not copilot.exists()

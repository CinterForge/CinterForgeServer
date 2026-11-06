#!/usr/bin/env python3
"""Headless Bocfel/Emglken host for deterministic IF maintenance.

This is deliberately a Dumb-Frotz-shaped stdio adapter: the existing Solution
walker remains authoritative, while the VM underneath it is the same Bocfel
WASM payload used by IFPlayer in the browser.  It is build/maintenance-only.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

from cinter.io.HopeFileIO import cinterforgeBuildsRootPath


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[5]


def _web_root(repo_root: Path) -> Path:
    storage = str(os.environ.get("CINTERFORGE_STORAGE_ROOT") or "").strip()
    return (Path(storage).expanduser().resolve() / "BocfelWASM" / "Web") if storage else (cinterforgeBuildsRootPath(repo_root) / "BocfelWASM" / "Web")


def _prepare_factory(source: str) -> str:
    # The distributed Emscripten file is an ES module. MiniRacer evaluates
    # scripts, so give import.meta a stable inert URL and expose the factory on
    # globalThis. The Node-only dynamic import remains unreachable because this
    # host intentionally does not define process.
    source = source.replace("import.meta.url", '"file:///cinterforge/bocfel.js"')
    source = source.replace('const {createRequire} = await import("module");', 'const createRequire = null;')
    source = re.sub(r"\bexport\s+default\s+Module\s*;\s*$", "globalThis.__CinterBocfelFactory = Module;", source, flags=re.MULTILINE)
    if "globalThis.__CinterBocfelFactory = Module;" not in source:
        raise RuntimeError("Bocfel Emscripten module shape changed: export default Module not found")
    return source


_HOST_JS = r'''
globalThis.window = globalThis;
globalThis.console = globalThis.console || {log(){}, warn(){}, error(){}};
globalThis.URL = globalThis.URL || class URL { constructor(path, base) { this.href = String(path); } toString() { return this.href; } static canParse() { return false; } };
globalThis.performance = globalThis.performance || {now:() => Date.now()};
globalThis.TextEncoder = globalThis.TextEncoder || class TextEncoder { encode(s) { const x=unescape(encodeURIComponent(String(s))); const a=new Uint8Array(x.length); for(let i=0;i<x.length;i++) a[i]=x.charCodeAt(i); return a; } };
globalThis.TextDecoder = globalThis.TextDecoder || class TextDecoder { decode(a) { let s=''; const u=new Uint8Array(a && a.buffer ? a.buffer : a || 0, a && a.byteOffset || 0, a && a.byteLength !== undefined ? a.byteLength : undefined); for(let i=0;i<u.length;i++) s += String.fromCharCode(u[i]); try { return decodeURIComponent(escape(s)); } catch (_) { return s; } } };
globalThis.__cinterEntropy = 0x6d2b79f5;
// Emscripten's WASI random_get selects crypto.getRandomValues when the module
// is initialized.  The maintenance runner must own that entropy source even if
// the embedding JS engine already exposes crypto; otherwise --random-seed is
// also controls deterministic host entropy; Bocfel itself is seeded separately with -z.
globalThis.crypto = {getRandomValues(view) {
  for (let i=0;i<view.length;i++) {
    let x = globalThis.__cinterEntropy >>> 0;
    x ^= (x << 13) >>> 0;
    x ^= x >>> 17;
    x ^= (x << 5) >>> 0;
    globalThis.__cinterEntropy = x >>> 0;
    view[i] = x & 0xff;
  }
  return view;
}};


class CinterHeadlessBocfel {
  constructor(story, storyName) {
    this.story = story;
    this.storyName = storyName;
    this.accept = null;
    this.generation = 0;
    this.inputWindow = 0;
    this.inputType = '';
    this.timer = 0;
    this.output = [];
    this.ready = false;
  }
  dialog() {
    const self = this;
    return {
      async: true,
      get_dirs: () => ({storyfile:'/', system_cwd:'/', temp:'/', working:'/'}),
      set_storyfile_dir: path => ({storyfile:path, working:path}),
      read: path => Promise.resolve(path === self.storyName || path.endsWith('/' + self.storyName) ? self.story : null),
      write: () => Promise.resolve(),
      delete: () => Promise.resolve(),
      exists: path => Promise.resolve(path === self.storyName || path.endsWith('/' + self.storyName)),
    };
  }
  glkOte() {
    return {
      init: opts => {
        this.accept = opts.accept;
        this.accept({type:'init', gen:0, metrics:{width:80,height:24}, support:['timer','hyperlinks']});
      },
      update: data => {
        if (data && data.gen !== undefined) this.generation = data.gen;
        if (data && data.timer !== undefined) this.timer = Number(data.timer || 0);
        if (data && Array.isArray(data.input)) {
          const request = data.input.find(item => item && (item.type === 'line' || item.type === 'char'));
          if (request && request.id !== undefined) {
            this.inputWindow = request.id;
            this.inputType = request.type;
            this.ready = true;
          }
        }
        if (data && Array.isArray(data.content)) {
          for (const win of data.content) {
            for (const line of (win && Array.isArray(win.text) ? win.text : [])) {
              const text = (line && Array.isArray(line.content) ? line.content : [])
                .map(part => typeof part === 'string' ? part : String((part && part.text) || '')).join('');
              if (text) this.output.push(text);
            }
          }
        }
      },
    };
  }
  flush() { const text = this.output.join('\n'); this.output.length = 0; return text; }
  marker() { return this.inputType === 'char' ? ')' : (this.timer > 0 ? 'T' : '>'); }
  submit(value) {
    if (!this.ready) throw new Error('Bocfel is not waiting for input');
    this.output.length = 0;
    this.ready = false;
    const text = String(value || '');
    this.accept(this.inputType === 'char'
      ? {type:'char', gen:this.generation, window:this.inputWindow, value:text.charAt(0) || ' '}
      : {type:'line', gen:this.generation, window:this.inputWindow, value:text});
  }
}

globalThis.__cinterStart = async function() {
  const vm = await globalThis.__CinterBocfelFactory({wasmBinary:globalThis.__cinterWasmBinary});
  const host = new CinterHeadlessBocfel(globalThis.__cinterStoryBinary, globalThis.__cinterStoryName);
  globalThis.__cinterHost = host;
  // Bocfel itself owns Z-machine @random semantics.  Pass its documented -s
  // seed option through Emglken argv; host/WASI entropy is not a substitute for
  // seeding Bocfel's PRNG.  The story filename remains the final positional arg.
  vm.start({Dialog:host.dialog(), GlkOte:host.glkOte(), arguments:['-z', String(globalThis.__cinterRandomSeed), globalThis.__cinterStoryName]});
  return true;
};
globalThis.__cinterSubmit = function(value) { globalThis.__cinterHost.submit(value); return true; };
globalThis.__cinterState = function() {
  const h = globalThis.__cinterHost;
  return JSON.stringify({ready:h.ready, inputType:h.inputType, marker:h.marker(), timer:h.timer, output:h.flush()});
};
'''


class BocfelHeadless:
    def __init__(self, story: Path, web_root: Path, random_seed: int = 1):
        try:
            from py_mini_racer import MiniRacer
        except ImportError as exc:
            raise RuntimeError(
                "Bocfel maintenance execution requires mini-racer. Run CinterForge setup so requirements.txt is installed."
            ) from exc
        bocfel_js = web_root / "bocfel.js"
        bocfel_wasm = web_root / "bocfel.wasm"
        if not bocfel_js.is_file() or not bocfel_wasm.is_file():
            raise RuntimeError(f"Bocfel WASM runtime is incomplete: {web_root}")
        self.ctx = MiniRacer()
        self.ctx.eval(_prepare_factory(bocfel_js.read_text(encoding="utf-8")), timeout_sec=15)
        self.ctx.eval(_HOST_JS, timeout_sec=5)
        # MiniRacer exposes V8 SharedArrayBuffer storage directly as a writable
        # Python buffer.  Create each buffer *as the global itself* and fill the
        # returned view in-place.  Assigning the returned JS buffer wrapper back
        # through JSObject.__setitem__ asks MiniRacer to convert a JS object as a
        # Python value and raises JSConversionException.
        def _load_binary(global_name: str, path: Path) -> None:
            size = path.stat().st_size
            # MiniRacer can expose SharedArrayBuffer storage to Python, but the
            # Emscripten/Emglken APIs consume Uint8Array just like the proven
            # browser host. Keep the SAB only as private writable backing and
            # expose a typed view as the actual global passed to Bocfel/Dialog.
            backing_name = global_name + "Backing"
            buffer = self.ctx.eval(
                f"globalThis[{json.dumps(backing_name)}] = new SharedArrayBuffer({size}); "
                f"globalThis[{json.dumps(global_name)}] = new Uint8Array(globalThis[{json.dumps(backing_name)}]); "
                f"globalThis[{json.dumps(backing_name)}]"
            )
            with path.open("rb") as stream:
                read = stream.readinto(buffer)
            if read != size:
                raise RuntimeError(f"short read staging {path}: expected {size} bytes, got {read}")

        _load_binary("__cinterWasmBinary", bocfel_wasm)
        _load_binary("__cinterStoryBinary", story)
        self.ctx.eval(f"globalThis.__cinterStoryName = {json.dumps(story.name)}")
        self.ctx.eval(f"globalThis.__cinterRandomSeed = {max(1, int(random_seed))}; globalThis.__cinterEntropy = globalThis.__cinterRandomSeed >>> 0")
        promise = self.ctx.eval("__cinterStart()", timeout_sec=5)
        promise.get(timeout=15)
        # __cinterState() intentionally drains the JS output queue. Preserve
        # every startup fragment while polling so the stdio transcript begins
        # with the VM banner exactly as the old console interpreter did. This
        # is required by solution provenance checks (release/serial markers).
        startup_output: list[str] = []
        state: dict[str, Any] = {}
        for _ in range(500):
            state = self.state()
            fragment = str(state.get("output") or "")
            if fragment:
                startup_output.append(fragment)
            if state.get("ready"):
                break
            # Evaluating state also gives V8 a chance to drain pending promise
            # jobs; the tiny sleep prevents a failed host from busy-spinning.
            time.sleep(0.01)
        if not state.get("ready"):
            raise RuntimeError(f"Bocfel WASM did not reach an input request; state={state!r}")
        # Match the browser host: startup title/splash screens which request a
        # single key are advanced with SPACE until the first real line prompt.
        for _ in range(8):
            if state.get("inputType") != "char":
                break
            state = self.submit(" ")
            fragment = str(state.get("output") or "")
            if fragment:
                startup_output.append(fragment)
        if state.get("inputType") != "line":
            raise RuntimeError(f"Bocfel WASM startup did not reach line input: {state.get('inputType')!r}")
        self.startup_output = "\n".join(startup_output)

    def state(self) -> dict[str, Any]:
        return json.loads(str(self.ctx.eval("__cinterState()", timeout_sec=5)))

    def submit(self, value: str) -> dict[str, Any]:
        fn = self.ctx.eval("__cinterSubmit")
        fn(value, timeout_sec=5)
        state: dict[str, Any] = {}
        for _ in range(800):
            state = self.state()
            if state.get("ready"):
                return state
            time.sleep(0.01)
        raise RuntimeError(f"Bocfel WASM did not request input after command {value!r}")

    def close(self) -> None:
        close = getattr(self.ctx, "close", None)
        if callable(close):
            close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--story")
    parser.add_argument("--web-root")
    parser.add_argument("--random-seed", type=int, default=1)
    args, rest = parser.parse_known_args(argv)
    story_value = args.story or (rest[-1] if rest else "")
    if not story_value:
        raise RuntimeError("Bocfel stdio host requires a story path")
    story = Path(story_value).expanduser().resolve()
    web = Path(args.web_root).expanduser().resolve() if args.web_root else _web_root(_repo_root())
    host = BocfelHeadless(story, web, random_seed=args.random_seed)
    try:
        # BocfelHeadless polls/drains Glk output while booting. Emit the saved
        # startup transcript first so callers see the title/release/serial
        # banner before the first input marker.
        if host.startup_output:
            sys.stdout.write(host.startup_output + ("" if host.startup_output.endswith("\n") else "\n"))
        state = host.state()
        if state.get("output"):
            sys.stdout.write(str(state["output"]) + "\n")
        sys.stdout.write(str(state.get("marker") or ">") + " ")
        sys.stdout.flush()
        for raw in sys.stdin:
            command = raw.rstrip("\r\n")
            state = host.submit(command)
            output = str(state.get("output") or "")
            if output:
                sys.stdout.write(output + ("\n" if not output.endswith("\n") else ""))
            if state.get("ready"):
                sys.stdout.write(str(state.get("marker") or ">") + " ")
            sys.stdout.flush()
    finally:
        host.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

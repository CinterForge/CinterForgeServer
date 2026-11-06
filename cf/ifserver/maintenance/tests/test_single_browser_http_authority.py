from pathlib import Path


def test_browser_engine_never_constructs_loopback_port_urls():
    engine = Path(__file__).resolve().parents[3] / 'Runtime' / 'Engine'
    offenders = []
    for path in engine.rglob('*.js'):
        text = path.read_text(encoding='utf-8', errors='replace')
        if 'http://127.0.0.1:' in text or 'http://localhost:' in text:
            offenders.append(str(path.relative_to(engine)))
    assert offenders == [], f'browser code must use the fixed authoring/presentation authority, not explicit loopback ports: {offenders}'


def test_runtime_routes_live_browser_api_to_authoring_base_not_control_ports():
    runtime = (Path(__file__).resolve().parents[3] / 'Runtime/Engine/Play/CIFRuntime.js').read_text(encoding='utf-8')
    start = runtime.index('static runtimeBaseForGame')
    end = runtime.index('static storyResourceUrl', start)
    block = runtime[start:end]
    assert 'CINTERFORGE_IF_AUTHORING_BASE' in block
    assert 'CINTERFORGE_IF_CONTROL_PORTS' not in block
    assert '127.0.0.1' not in block

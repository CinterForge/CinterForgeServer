#!/usr/bin/env python3
"""Archive build diagnostics in DerivedData for macOS, Windows and Linux.

Run after build verification, including when verification fails. Only diagnostics
for the selected platform/configuration are included; never archive build binaries.
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--builds-root', type=Path, required=True)
    parser.add_argument('--platform', choices=('macos', 'windows', 'linux'), required=True)
    parser.add_argument('--configuration', required=True)
    args = parser.parse_args()
    derived = args.builds_root.resolve() / 'DerivedData'
    logs = derived / 'Logs'
    logs.mkdir(parents=True, exist_ok=True)
    config = args.configuration
    platform = args.platform
    archive = derived / f'BuildReports_{platform}_{config}.zip'
    # Include the selected build's log and integrity report, plus any other
    # explicitly platform/configuration-scoped build diagnostics.
    chosen = []
    for path in sorted(logs.iterdir()):
        if not path.is_file() or path.suffix.lower() not in {'.json', '.log', '.txt', '.xml'}:
            continue
        name = path.name.lower()
        if config.lower() not in name:
            continue
        if not any(token in name for token in ('build', 'integrity', 'verify', 'validation', 'stage')):
            continue
        # Generic build_CinterForge_<config>.log is macOS in the current
        # scripts; Windows writes the same name, but in its own Builds root.
        if name.startswith('build_integrity_') and f'_{platform}_' not in name:
            continue
        chosen.append(path)
    expected = [logs / f'build_CinterForge_{config}.log',
                logs / f'build_integrity_{platform}_{config}.json']
    missing = [str(path.relative_to(derived)) for path in expected if not path.is_file()]
    manifest = {
        'schema_version': 1,
        'platform': platform,
        'configuration': config,
        'created_at': datetime.now(timezone.utc).isoformat(),
        'builds_root': str(args.builds_root.resolve()),
        'archive': str(archive),
        'files': [str(path.relative_to(derived)) for path in chosen],
        'missing_expected_reports': missing,
    }
    integrity = logs / f'build_integrity_{platform}_{config}.json'
    if integrity.is_file():
        try:
            data = json.loads(integrity.read_text(encoding='utf-8'))
            manifest['readiness'] = data.get('readiness', {})
            manifest['runtime_observations'] = data.get('runtime_observations', [])
            manifest['installed_content_observations'] = data.get('installed_content_observations', [])
            manifest['integrity_checks'] = [
                {'name': check.get('name'), 'status': check.get('status'), 'detail': check.get('detail')}
                for check in data.get('checks', [])
            ]
        except (OSError, ValueError) as exc:
            manifest['integrity_report_error'] = str(exc)
    with ZipFile(archive, 'w', compression=ZIP_DEFLATED, compresslevel=6) as output:
        output.writestr('BuildReportManifest.json', json.dumps(manifest, indent=2) + '\n')
        for path in chosen:
            output.write(path, str(path.relative_to(derived)))
    print(f'[build reports] Archive: {archive} ({len(chosen)} diagnostics)')
    if missing:
        print(f'[build reports] Missing expected diagnostics: {missing}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

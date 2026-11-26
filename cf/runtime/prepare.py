"""Prepare an existing, stopped Bedrock server world using the shipped packs.

Run from the extracted deployment directory; no Server or Terminal imports.
The operator must stop BDS and back up the world before running this command.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from CinterForgeBedrockAccess import install_world_status_bridge, install_selected_world_pack, install_testgrounds_pack
from terminal_mount import seed_slots


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server-root', required=True, type=Path)
    parser.add_argument('--world', required=True, type=Path)
    parser.add_argument('--stopped-and-backed-up', action='store_true', required=True)
    packs = parser.add_mutually_exclusive_group()
    packs.add_argument('--pack', type=Path, help='Local verified .mcaddon to install')
    packs.add_argument('--remove-pack', action='store_true', help='Remove only the previously selected Add-On registrations')
    parser.add_argument('--test-grounds', action='store_true', help='Enable optional CinterForge Test Grounds; fixture generation is an explicit console action')
    parser.add_argument('--pack-sha256', help='Expected SHA-256 from the published Add-On record')
    args = parser.parse_args()
    record = None
    if args.pack is not None:
        if (args.pack.suffix.lower() != '.mcaddon' or args.pack.is_symlink() or not args.pack.is_file()
                or not re.fullmatch(r'[0-9a-f]{64}', args.pack_sha256 or '')):
            parser.error('--pack requires an existing .mcaddon and its lowercase --pack-sha256')
        with args.pack.open('rb') as handle:
            if hashlib.file_digest(handle, 'sha256').hexdigest() != args.pack_sha256:
                parser.error('Selected Add-On SHA-256 mismatch')
        record = {'name': args.pack.stem, 'bytes': args.pack.stat().st_size, 'sha256': args.pack_sha256}
    elif args.pack_sha256 is not None:
        parser.error('--pack-sha256 requires --pack')
    root, world = args.server_root.resolve(strict=True), args.world.resolve(strict=True)
    if not (root / 'server.properties').is_file():
        parser.error('Expected an existing BDS root containing server.properties')
    if world.parent != root / 'worlds' or not (world / 'level.dat').is_file():
        parser.error('Expected an existing world directly inside the BDS worlds directory')
    if args.world.is_symlink() or args.server_root.is_symlink() or (root / 'worlds').is_symlink():
        parser.error('Linked server/world roots are not supported')
    deployment = Path(__file__).resolve().parent
    manifest = json.loads((deployment / 'manifest.json').read_text('utf-8'))
    if manifest.get('schema') != 'cinterforge.runtime.deployment.v1':
        parser.error('Unrecognized Runtime deployment manifest')
    for member, expected in manifest['files'].items():
        path = deployment / member
        if not path.resolve().is_relative_to(deployment) or path.is_symlink() or not path.is_file():
            parser.error('Missing or unsafe deployment member: ' + member)
        with path.open('rb') as handle:
            if hashlib.file_digest(handle, 'sha256').hexdigest() != expected:
                parser.error('Deployment SHA-256 mismatch: ' + member)
    install_world_status_bridge(root, world, deployment / 'bedrock_status_bridge')
    if args.pack is not None or args.remove_pack:
        install_selected_world_pack(root, world, record, args.pack, report=print)
    if args.test_grounds:
        install_testgrounds_pack(root, world, deployment / 'bedrock_testgrounds')
    seed_slots(root)
    print('CinterForge packs and reserved structure slots prepared. Start the compatible Endstone server after installing its plugins.')


if __name__ == '__main__':
    main()

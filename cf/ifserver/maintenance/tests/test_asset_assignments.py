#========= Copyright 2025+, CinterForge, Inc. All rights reserved. ============
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cinter.ifserver.assets import asset_management as am
from cinter.ifserver.data import world_data as wd


class AssetAssignmentTests(unittest.TestCase):
    def test_room_and_object_support_one_default_3d_plus_supporting_assets(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); canonical=root/'cca'; editable=root/'editable'; canonical.mkdir(); editable.mkdir()
            for kind,node_id in [('rooms','room1'),('objects','obj1')]:
                (canonical/f'{kind}.json').write_text(json.dumps({'records':{node_id:{'id':node_id,'name':node_id,'asset3d':'','image':'','assets':[]}}}))
            with patch.object(wd,'canonical_dir',return_value=canonical), patch.object(wd,'editable_dir',return_value=editable):
                room=wd.add_asset_assignment('cca','rooms','room1','Objects/room/room.glb','3d',primary=True)
                room=wd.add_asset_assignment('cca','rooms','room1','Animated/Mixamo/guide/guide.glb','character',primary=True)
                room=wd.add_asset_assignment('cca','rooms','room1','Images/room/room.jpg','image')
                room=wd.add_asset_assignment('cca','rooms','room1','Animations/walk/walk.fbx','animation')
                self.assertEqual(room['asset3d'],'Animated/Mixamo/guide/guide.glb')
                primaries=[a for a in room['assets'] if a.get('primary') and a.get('kind') in wd.DEFAULT_3D_KINDS]
                self.assertEqual(len(primaries),1)
                self.assertEqual(primaries[0]['kind'],'character')
                self.assertEqual(json.loads((editable/'rooms.json').read_text())['records']['room1'],room)
                self.assertEqual(json.loads((canonical/'rooms.json').read_text())['records']['room1']['assets'],[])
                obj=wd.add_asset_assignment('cca','objects','obj1','Objects/lamp/lamp.glb','3d',primary=True)
                self.assertEqual(obj['asset3d'],'Objects/lamp/lamp.glb')
                room=wd.remove_asset_assignment('cca','rooms','room1','Animated/Mixamo/guide/guide.glb','character')
                self.assertEqual(room['asset3d'],'Objects/room/room.glb')
                self.assertEqual(sum(1 for a in room['assets'] if a.get('primary') and a.get('kind') in wd.DEFAULT_3D_KINDS),1)

    def test_apply_to_graph_consumes_default_and_supporting_assets(self):
        # WorldData assignments are authoritative and survive absence of local cache bytes.
        with tempfile.TemporaryDirectory() as td:
            assets=Path(td)/'Assets'
            for rel in ('Objects/room.glb','Objects/lamp.glb','Animations/glow.fbx'):
                path=assets/rel; path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(b'asset')
            graph={'nodes':[{'id':'room1','type':'object','semantic_role':'room'},{'id':'obj1','type':'object','semantic_role':'object'}]}
            datasets={
                'rooms':{'records':{'room1':{'name':'Room','asset3d':'Builds/InteractiveFiction/Assets/Objects/room.glb','assets':[{'kind':'3d','path':'Builds/InteractiveFiction/Assets/Objects/room.glb','primary':True}]}}},
                'objects':{'records':{'obj1':{'name':'Lamp','asset3d':'Builds/InteractiveFiction/Assets/Objects/lamp.glb','assets':[{'kind':'animation','path':'Builds/InteractiveFiction/Assets/Animations/glow.fbx'}]}}},
            }
            with patch.object(am,'assets_root',return_value=assets):
                result=wd.apply_to_graph(graph,datasets)
            room=result['nodes'][0]; obj=result['nodes'][1]
            self.assertEqual(room['asset3d'],'Builds/InteractiveFiction/Assets/Objects/room.glb')
            self.assertEqual(room['assets'][0]['primary'],True)
            self.assertEqual(obj['asset3d'],'Builds/InteractiveFiction/Assets/Objects/lamp.glb')
            self.assertEqual(obj['assets'][0]['kind'],'animation')


class AssetSyncReconcileTests(unittest.TestCase):
    def _put(self,root,rel,data):
        p=root/rel; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(data); return p



    def test_sync_bootstraps_when_simulated_remote_does_not_exist(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); assets=root/'Assets'; missing=root/'Cloudflare'/'Assets'
            asset=self._put(assets,'Objects/chair/chair.glb',b'CHAIR')
            manifest=assets/'Objects/chair/manifest.json'; manifest.write_text(json.dumps({'name':'chair','category':'Objects','versions':[{'file':'chair.glb','sha256':am._sha256(asset)}]}))
            state=root/'sync.json'
            with patch.object(am,'assets_root',return_value=assets), patch.object(am,'_sync_state_path',return_value=state), patch.object(am,'_using_linux_cloudflare_simulation',return_value=True), patch.object(am,'_linux_simulated_cloudflare_root',return_value=missing):
                result=am.sync_official()
            self.assertTrue(result['ok'])
            self.assertTrue(result['reconcile']['bootstrap'])
            self.assertTrue((missing/'index.json').is_file())
            self.assertTrue(state.is_file())


if __name__=='__main__': unittest.main()

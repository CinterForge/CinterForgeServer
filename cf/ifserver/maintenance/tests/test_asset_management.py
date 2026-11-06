from __future__ import annotations

import json
import io
import os
import shutil
import struct
import tempfile
import unittest
import zipfile
import pytest
from pathlib import Path
from unittest.mock import patch

from cinter.ifserver.assets import asset_management as am
from cinter.ifserver.assets import asset_library as al
from cinter.ifserver.assets import objaverse as ov


def write_glb(path: Path, *, animated: bool, mixamo: bool) -> None:
    names = ["Root"]
    if mixamo:
        names += [
            "mixamorig:Hips","mixamorig:Spine","mixamorig:Spine1","mixamorig:Spine2",
            "mixamorig:Neck","mixamorig:Head","mixamorig:LeftShoulder","mixamorig:RightShoulder",
            "mixamorig:LeftArm","mixamorig:RightArm","mixamorig:LeftForeArm","mixamorig:RightForeArm",
            "mixamorig:LeftHand","mixamorig:RightHand","mixamorig:LeftUpLeg","mixamorig:RightUpLeg",
            "mixamorig:LeftLeg","mixamorig:RightLeg","mixamorig:LeftFoot","mixamorig:RightFoot",
        ]
    nodes = [{"name": name} for name in names]
    doc = {"asset":{"version":"2.0"},"nodes":nodes}
    if mixamo:
        doc["skins"]=[{"joints":list(range(1,len(nodes)))}]
    if animated:
        doc["animations"]=[{"name":"Idle","channels":[],"samplers":[]}]
    raw=json.dumps(doc,separators=(",",":")).encode("utf-8")
    raw += b" " * ((4-len(raw)%4)%4)
    total=12+8+len(raw)
    path.write_bytes(b"glTF"+struct.pack("<II",2,total)+struct.pack("<I4s",len(raw),b"JSON")+raw)


class AssetManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="asset-management-test-")
        self.root=Path(self.temp.name)/"Assets"
        self.logroot=Path(self.temp.name)/"Storage"
        self.old_assets=os.environ.get("CINTERFORGE_ASSETS_ROOT")
        self.old_storage=os.environ.get("CINTERFORGE_STORAGE_ROOT")
        os.environ["CINTERFORGE_ASSETS_ROOT"]=str(self.root)
        os.environ["CINTERFORGE_STORAGE_ROOT"]=str(self.logroot)

    def tearDown(self):
        if self.old_assets is None: os.environ.pop("CINTERFORGE_ASSETS_ROOT",None)
        else: os.environ["CINTERFORGE_ASSETS_ROOT"]=self.old_assets
        if self.old_storage is None: os.environ.pop("CINTERFORGE_STORAGE_ROOT",None)
        else: os.environ["CINTERFORGE_STORAGE_ROOT"]=self.old_storage
        self.temp.cleanup()

    def test_save_versions_use_full_search_phrase_without_parenthesized_qualifiers(self):
        src=Path(self.temp.name)/"lantern.glb"; write_glb(src,animated=False,mixamo=False)
        one=am.save_version(source_path=src,query="brass lantern ( lit )",provider="objaverse",kind="3d",asset_id="uid-1",metadata={"title":"Lantern","license":"CC0","creator":{"name":"Alice"}})
        two=am.save_version(source_path=src,query="brass lantern ( unlit )",provider="objaverse",kind="3d",asset_id="uid-2",metadata={"title":"Lantern 2","attribution":"Bob"})
        self.assertEqual(one["relative_path"],"Objects/brass_lantern/brass_lantern.glb")
        self.assertEqual(two["relative_path"],"Objects/brass_lantern/brass_lantern2.glb")
        manifest=json.loads((self.root/"Objects/brass_lantern/manifest.json").read_text())
        self.assertEqual(manifest["name"],"brass_lantern")
        self.assertEqual(manifest["version_count"],2)
        self.assertEqual(manifest["versions"][0]["search_query"],"brass lantern ( lit )")
        self.assertEqual(manifest["versions"][0]["metadata"]["creator"]["name"],"Alice")
        self.assertEqual(manifest["versions"][1]["metadata"]["attribution"],"Bob")
        self.assertEqual(manifest["last_viewed"],"brass_lantern2.glb")



    def test_search_name_removes_multiple_and_nested_parenthesized_qualifiers(self):
        self.assertEqual(am.search_name("brass lantern (lit) (old)"), "brass_lantern")
        self.assertEqual(am.search_name("brass (very (bright)) lantern"), "brass_lantern")
        self.assertEqual(am.search_name("  brass   lantern   "), "brass_lantern")



    def test_merge_preserves_objaverse_thumbnail_and_renames_it_with_colliding_version(self):
        local=Path(self.temp.name)/"local.glb"; write_glb(local,animated=False,mixamo=False)
        local_thumb=Path(self.temp.name)/"local.jpg"; local_thumb.write_bytes(b"LOCAL-THUMB")
        am.save_version(source_path=local,query="chair",provider="objaverse",kind="3d",asset_id="local",metadata={},thumbnail_path=local_thumb)
        incoming_root=Path(self.temp.name)/"Incoming"
        incoming_folder=incoming_root/"Objects/chair"; incoming_folder.mkdir(parents=True)
        incoming_asset=incoming_folder/"chair.glb"; incoming_asset.write_bytes(b"SHARED-DIFFERENT")
        incoming_thumb=incoming_folder/"chair.thumb.jpg"; incoming_thumb.write_bytes(b"SHARED-THUMB")
        (incoming_folder/"manifest.json").write_text(json.dumps({"name":"chair","category":"Objects","versions":[{"file":"chair.glb","thumbnail_file":"chair.thumb.jpg","sha256":am._sha256(incoming_asset),"provider":"objaverse","kind":"3d","asset_id":"shared","metadata":{}}]}))
        result=am.merge_library(incoming_root,self.root)
        self.assertEqual(result["renamed"],1)
        manifest=json.loads((self.root/"Objects/chair/manifest.json").read_text())
        self.assertEqual(manifest["version_count"],2)
        incoming=next(v for v in manifest["versions"] if v.get("asset_id")=="shared")
        self.assertEqual(incoming["file"],"chair2.glb")
        self.assertEqual(incoming["thumbnail_file"],"chair2.thumb.jpg")
        self.assertEqual((self.root/"Objects/chair/chair2.thumb.jpg").read_bytes(),b"SHARED-THUMB")

    def test_objaverse_thumbnail_download_caches_local_file(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): return False
            def read(self,limit): return b"REMOTE-THUMB"
        with patch.object(ov,"output_dir",return_value=Path(self.temp.name)/"ObjaverseCache"), patch.object(ov.urllib.request,"urlopen",return_value=Response()) as opened:
            path=ov._download_thumbnail("uid:lamp","https://cdn.example/lamp.png")
            self.assertIsNotNone(path)
            self.assertEqual(path.read_bytes(),b"REMOTE-THUMB")
            second=ov._download_thumbnail("uid:lamp","https://cdn.example/lamp.png")
            self.assertEqual(second,path)
            self.assertEqual(opened.call_count,1)

    def test_objaverse_animation_classification_and_mixamo_detection(self):
        fixed=Path(self.temp.name)/"fixed.glb"; write_glb(fixed,animated=True,mixamo=False)
        compatible=Path(self.temp.name)/"person.glb"; write_glb(compatible,animated=True,mixamo=True)
        a=am.save_version(source_path=fixed,query="clock machine",provider="objaverse",kind="3d",asset_id="fixed",metadata={"animation_count":1})
        b=am.save_version(source_path=compatible,query="person hero",provider="objaverse",kind="3d",asset_id="person",metadata={"animation_count":1})
        self.assertIn("Animated/Fixed/clock_machine/",a["relative_path"])
        self.assertIn("Animated/Mixamo/person_hero/",b["relative_path"])
        self.assertTrue(b["manifest"]["versions"][0]["inspection"]["mixamo_compatible_rig"])

    def test_mixamo_animation_only_accepts_fbx(self):
        fbx=Path(self.temp.name)/"walk.fbx"; fbx.write_bytes(b"FBX animation test")
        saved=am.save_version(source_path=fbx,query="walk forward",provider="mixamo",kind="animation",asset_id="walk",metadata={"frames":30})
        self.assertEqual(saved["relative_path"],"Animations/walk_forward/walk_forward.fbx")
        glb=Path(self.temp.name)/"bad.glb"; write_glb(glb,animated=True,mixamo=True)
        with self.assertRaises(ValueError):
            am.save_version(source_path=glb,query="bad",provider="mixamo",kind="animation",asset_id="bad",metadata={})

    def test_view_delete_and_default_animation(self):
        char=Path(self.temp.name)/"char.glb"; write_glb(char,animated=False,mixamo=True)
        am.save_version(source_path=char,query="abe character (first)",provider="mixamo",kind="3d",asset_id="abe",metadata={})
        am.save_version(source_path=char,query="abe character (second)",provider="mixamo",kind="3d",asset_id="abe2",metadata={})
        fbx=Path(self.temp.name)/"idle.fbx"; fbx.write_bytes(b"FBX idle")
        am.save_version(source_path=fbx,query="idle pose",provider="mixamo",kind="animation",asset_id="idle",metadata={})
        manifest=am.set_default_animation("Animated/Mixamo/abe_character","Animations/idle_pose","idle_pose.fbx")
        self.assertEqual(manifest["default_animation"]["pose_frame"],0)
        am.mark_viewed("Animated/Mixamo/abe_character","abe_character2.glb")
        result=am.delete_version("Animated/Mixamo/abe_character","abe_character2.glb")
        self.assertEqual(result["remaining"],1)
        manifest=json.loads((self.root/"Animated/Mixamo/abe_character/manifest.json").read_text())
        self.assertEqual(manifest["last_viewed"],"abe_character.glb")

    def test_merge_deduplicates_identical_and_renames_true_collision(self):
        local=Path(self.temp.name)/"local.glb"; local.write_bytes(b"LOCAL")
        am.save_version(source_path=local,query="tree (oak)",provider="objaverse",kind="3d",asset_id="local",metadata={})
        incoming=Path(self.temp.name)/"incoming"; folder=incoming/"Objects/tree"; folder.mkdir(parents=True)
        same=folder/"tree.glb"; same.write_bytes(b"LOCAL")
        different=folder/"tree2.glb"; different.write_bytes(b"OFFICIAL")
        manifest={"schema":am.SCHEMA,"name":"tree","category":"Objects","subgroup":"","versions":[
            {"file":"tree.glb","provider":"objaverse","kind":"3d","asset_id":"same","sha256":am._sha256(same),"metadata":{}},
            {"file":"tree2.glb","provider":"objaverse","kind":"3d","asset_id":"different","sha256":am._sha256(different),"metadata":{}},
        ]}
        (folder/"manifest.json").write_text(json.dumps(manifest))
        first=am.merge_library(incoming)
        self.assertEqual(first["skipped"],1); self.assertEqual(first["copied"],1)
        second=am.merge_library(incoming)
        self.assertEqual(second["skipped"],2); self.assertEqual(second["copied"],0)
        out=json.loads((self.root/"Objects/tree/manifest.json").read_text())
        self.assertEqual(out["version_count"],2)

    def test_merge_true_filename_collision_is_renamed_not_overwritten(self):
        local=Path(self.temp.name)/"local.glb"; local.write_bytes(b"LOCAL")
        am.save_version(source_path=local,query="rock (stone)",provider="objaverse",kind="3d",asset_id="local",metadata={})
        incoming=Path(self.temp.name)/"collision"; folder=incoming/"Objects/rock"; folder.mkdir(parents=True)
        official=folder/"rock.glb"; official.write_bytes(b"OFFICIAL-DIFFERENT")
        (folder/"manifest.json").write_text(json.dumps({"name":"rock","category":"Objects","versions":[{"file":"rock.glb","sha256":am._sha256(official),"metadata":{}}]}))
        result=am.merge_library(incoming)
        self.assertEqual(result["renamed"],1); self.assertEqual(result["copied"],1)
        self.assertEqual((self.root/"Objects/rock/rock.glb").read_bytes(),b"LOCAL")
        self.assertEqual((self.root/"Objects/rock/rock2.glb").read_bytes(),b"OFFICIAL-DIFFERENT")

    def test_character_always_gets_saved_idle_as_default_animation(self):
        fbx=Path(self.temp.name)/"idle.fbx"; fbx.write_bytes(b"FBX idle")
        am.save_version(source_path=fbx,query="idle pose",provider="mixamo",kind="animation",asset_id="idle",metadata={})
        char=Path(self.temp.name)/"char.glb"; write_glb(char,animated=False,mixamo=True)
        saved=am.save_version(source_path=char,query="hero person",provider="mixamo",kind="3d",asset_id="hero",metadata={})
        self.assertEqual(saved["manifest"]["default_animation"]["file"], "idle_pose.fbx")
        self.assertEqual(saved["manifest"]["assigned_animations"][0]["file"], "idle_pose.fbx")

    def test_promotion_requires_runtime_success_and_records_failure(self):
        src=Path(self.temp.name)/"animated.glb"; write_glb(src,animated=True,mixamo=False)
        am.save_version(source_path=src,query="robot moving",provider="objaverse",kind="3d",asset_id="robot",metadata={"animation_count":1})
        refused=am.promote_fixed("Animated/Fixed/robot_moving")
        self.assertFalse(refused["promoted"]); self.assertTrue(refused["requires_runtime_test"])
        failed=am.record_mixamo_test("Animated/Fixed/robot_moving",success=False,details={"error":"no mapped bones"})
        self.assertFalse(failed["promoted"]); self.assertTrue((self.root/"Animated/Fixed/robot_moving").is_dir())
        passed=am.record_mixamo_test("Animated/Fixed/robot_moving",success=True,details={"mapped_targets":18,"babylon_animator_avatar":True})
        self.assertTrue(passed["promoted"]); self.assertTrue((self.root/"Animated/Mixamo/robot_moving").is_dir()); self.assertFalse((self.root/"Animated/Fixed/robot_moving").exists())

    def test_download_official_merges_without_deleting_local(self):
        local=Path(self.temp.name)/"local.png"; local.write_bytes(b"LOCALIMG")
        am.save_version(source_path=local,query="local image",provider="pd12m",kind="image",asset_id="l",metadata={})
        def fake_cloudflare(mode, target, **kwargs):
            self.assertEqual(mode,"download-sync")
            folder=Path(target)/"Objects/official"; folder.mkdir(parents=True,exist_ok=True)
            asset=folder/"official.glb"; asset.write_bytes(b"OFFICIAL")
            (folder/"manifest.json").write_text(json.dumps({"name":"official","category":"Objects","versions":[{"file":"official.glb","provider":"objaverse","kind":"3d","asset_id":"o","sha256":am._sha256(asset),"metadata":{}}]}))
            return "mocked"
        with patch.object(am,"_using_linux_cloudflare_simulation",return_value=False), patch.object(am,"_run_cloudflare",side_effect=fake_cloudflare):
            result=am.download_official()
        self.assertTrue(result["ok"]); self.assertTrue((self.root/"Images/local_image/local_image.png").is_file()); self.assertTrue((self.root/"Objects/official/official.glb").is_file())


    def test_download_official_reuses_persistent_transport_cache_between_launches(self):
        targets=[]
        def fake_cloudflare(mode, target, **kwargs):
            self.assertEqual(mode,"download-sync")
            target=Path(target); targets.append(target)
            marker=target/"cache-marker.bin"
            if not marker.exists(): marker.write_bytes(b"cached")
            folder=target/"Objects/official"; folder.mkdir(parents=True,exist_ok=True)
            asset=folder/"official.glb"; asset.write_bytes(b"OFFICIAL")
            (folder/"manifest.json").write_text(json.dumps({"name":"official","category":"Objects","versions":[{"file":"official.glb","provider":"objaverse","kind":"3d","asset_id":"o","sha256":am._sha256(asset),"metadata":{}}]}))
            return "mocked"
        with patch.object(am,"_using_linux_cloudflare_simulation",return_value=False), patch.object(am,"_run_cloudflare",side_effect=fake_cloudflare):
            am.download_official()
            am.download_official()
        self.assertEqual(len(targets),2)
        self.assertEqual(targets[0],targets[1])
        self.assertEqual(targets[0],self.logroot/"Manifest/OfficialAssetsTransportCache")
        self.assertEqual((targets[1]/"cache-marker.bin").read_bytes(),b"cached")


    def test_cloudflare_command_uses_existing_r2_helper_and_upload_guard(self):
        config=Path(self.temp.name)/"config.json"; config.write_text("{}")
        old_config=os.environ.get("CINTERFORGE_CONFIG_JSON"); os.environ["CINTERFORGE_CONFIG_JSON"]=str(config)
        try:
            fake=type("Completed",(),{"returncode":0,"stdout":"mock cloudflare ok\n"})()
            with patch.object(am.subprocess,"run",return_value=fake) as runner:
                am._run_cloudflare("upload-sync",self.root,allow_upload=True)
            args=runner.call_args.args[0]; env=runner.call_args.kwargs["env"]
            self.assertIn("cloudflare_r2_sync.py",args[1])
            self.assertIn("--allow-upload",args)
            self.assertEqual(env["CINTERFORGE_CLOUDFLARE_UPLOADS_ALLOWED"],"1")
            self.assertEqual(env["CINTERFORGE_SETUP_DISABLE_UPLOADS"],"0")
        finally:
            if old_config is None: os.environ.pop("CINTERFORGE_CONFIG_JSON",None)
            else: os.environ["CINTERFORGE_CONFIG_JSON"]=old_config

    def test_find_saved_version_reuses_exact_mixamo_animation(self):
        src=Path(self.temp.name)/"walk.fbx"; src.write_bytes(b"walk animation")
        saved=am.save_version(source_path=src,query="walk",provider="mixamo",kind="animation",asset_id="motion-walk",metadata={"license":"Mixamo"})
        found=am.find_saved_version(provider="mixamo",kind="animation",asset_id="motion-walk")
        self.assertIsNotNone(found)
        self.assertEqual(found["relative_path"],saved["relative_path"])
        self.assertEqual(am.find_saved_version(provider="mixamo",kind="animation",asset_id="different"),None)

    def test_authoritative_publish_and_setup_download_one_complete_asset_library(self):
        root=Path(self.temp.name)/"UnifiedPublishAssets"
        legacy=root/"Objects/legacy"; legacy.mkdir(parents=True)
        legacy_glb=legacy/"legacy.glb"; legacy_glb.write_bytes(b"LEGACY-GLB")
        (legacy/"manifest.json").write_text(json.dumps({
            "name":"legacy","category":"Objects","versions":[{
                "file":"legacy.glb","sha256":am._sha256(legacy_glb),"metadata":{}
            }]
        })+"\n")
        dragon=root/"Animated/Fixed/dragon"; dragon.mkdir(parents=True)
        dragon_glb=dragon/"dragon.glb"; dragon_glb.write_bytes(b"DRAGON")
        (dragon/"manifest.json").write_text(json.dumps({
            "name":"dragon","category":"Animated","versions":[{
                "file":"dragon.glb","sha256":am._sha256(dragon_glb),"metadata":{}
            }]
        })+"\n")
        rpg=root/"RPG/util"; rpg.mkdir(parents=True)
        (root/"RPG/assets.json").write_text('{"rpg":"current"}\n')
        (rpg/"HPBar.glb").write_bytes(b"HPBAR")

        remote=Path(self.temp.name)/"UnifiedRemote"
        with patch.object(am,"assets_root",return_value=root), \
             patch.object(am,"_using_linux_cloudflare_simulation",return_value=True), \
             patch.object(am,"_linux_simulated_cloudflare_root",return_value=remote):
            published=am.sync_official(reconcile_remote=False)
        self.assertTrue(published["ok"])
        index=json.loads((remote/"index.json").read_text())
        self.assertEqual(index["schema"],am._BUNDLE_SCHEMA)
        self.assertEqual(index["portable_contract_version"],0)
        self.assertIn("Objects/legacy/legacy.glb",index["files"])
        self.assertIn("Animated/Fixed/dragon/dragon.glb",index["files"])
        self.assertIn("RPG/util/HPBar.glb",index["files"])

        consumer=Path(self.temp.name)/"UnifiedConsumer"
        with patch.object(am,"_using_linux_cloudflare_simulation",return_value=True), \
             patch.object(am,"_linux_simulated_cloudflare_root",return_value=remote):
            downloaded=am.download_official(destination_root=consumer)
        self.assertTrue(downloaded["ok"])
        self.assertEqual((consumer/"Objects/legacy/legacy.glb").read_bytes(),b"LEGACY-GLB")
        self.assertEqual((consumer/"Animated/Fixed/dragon/dragon.glb").read_bytes(),b"DRAGON")
        self.assertEqual((consumer/"RPG/util/HPBar.glb").read_bytes(),b"HPBAR")

    def test_sync_downloads_then_uploads_union(self):
        calls=[]
        def fake_cloudflare(mode,target,**kwargs):
            calls.append((mode,Path(target),kwargs))
            if mode=="download-sync":
                folder=Path(target)/"Objects/shared"; folder.mkdir(parents=True,exist_ok=True)
                asset=folder/"shared.glb"; asset.write_bytes(b"SHARED")
                (folder/"manifest.json").write_text(json.dumps({"name":"shared","category":"Objects","versions":[{"file":"shared.glb","sha256":am._sha256(asset),"metadata":{}}]}))
            return "mocked"
        with patch.object(am,"_using_linux_cloudflare_simulation",return_value=False), patch.object(am,"_run_cloudflare",side_effect=fake_cloudflare):
            result=am.sync_official()
        self.assertTrue(result["ok"]); self.assertEqual([c[0] for c in calls],["download-sync","upload-sync"]); self.assertTrue(calls[1][2]["allow_upload"])

    def test_linux_sync_publishes_union_and_setup_updates_outdated_paths(self):
        simulated=Path(self.temp.name)/"Cloudflare"/"Assets"
        old_sim=os.environ.get("CINTERFORGE_ASSETS_SIMULATED_CLOUDFLARE_ROOT")
        os.environ["CINTERFORGE_ASSETS_SIMULATED_CLOUDFLARE_ROOT"]=str(simulated)
        try:
            local=Path(self.temp.name)/"chair.glb"; local.write_bytes(b"LOCAL-CHAIR")
            am.save_version(source_path=local,query="chair (wooden)",provider="objaverse",kind="3d",asset_id="local-chair",metadata={"origin":"local"})
            official_folder=simulated/"Objects"/"lamp"; official_folder.mkdir(parents=True,exist_ok=True)
            official=official_folder/"lamp.glb"; official.write_bytes(b"OFFICIAL-LAMP")
            (official_folder/"manifest.json").write_text(json.dumps({"name":"lamp","category":"Objects","versions":[{"file":"lamp.glb","sha256":am._sha256(official),"metadata":{"origin":"official"}}]}))
            with patch.object(am,"_using_linux_cloudflare_simulation",return_value=True):
                synced=am.sync_official()
            self.assertTrue(synced["simulated"])
            self.assertTrue((self.root/"Objects/lamp/lamp.glb").is_file())
            self.assertTrue((simulated/"index.json").is_file())
            index=json.loads((simulated/"index.json").read_text())
            self.assertEqual(index["schema"],am._BUNDLE_SCHEMA)
            self.assertIn("Objects/chair/chair.glb",index.get("files",{}))
            self.assertIn("Objects/lamp/lamp.glb",index.get("files",{}))
            self.assertTrue(any(row.get("root")=="Objects" for row in index.get("bundles",[])))

            shutil_target=Path(self.temp.name)/"FreshAssets"
            shutil_target.mkdir()
            unsynced=shutil_target/"Objects"/"chair"; unsynced.mkdir(parents=True)
            local_collision=unsynced/"chair.glb"; local_collision.write_bytes(b"OTHER-LOCAL")
            (unsynced/"manifest.json").write_text(json.dumps({"name":"chair","category":"Objects","versions":[{"file":"chair.glb","sha256":am._sha256(local_collision),"metadata":{"origin":"fresh-local"}}]}))
            with patch.object(am,"_using_linux_cloudflare_simulation",return_value=True):
                downloaded=am.download_official(destination_root=shutil_target)
            self.assertTrue(downloaded["simulated"])
            # Published paths are authoritative: setup updates an outdated local copy.
            # Local-only paths elsewhere remain untouched by the overlay.
            self.assertEqual((shutil_target/"Objects/chair/chair.glb").read_bytes(),b"LOCAL-CHAIR")
            self.assertFalse((shutil_target/"Objects/chair/chair2.glb").exists())
            self.assertTrue((shutil_target/"Objects/lamp/lamp.glb").is_file())
        finally:
            if old_sim is None: os.environ.pop("CINTERFORGE_ASSETS_SIMULATED_CLOUDFLARE_ROOT",None)
            else: os.environ["CINTERFORGE_ASSETS_SIMULATED_CLOUDFLARE_ROOT"]=old_sim

    def test_fresh_setup_preserves_distinct_incoming_versions_with_identical_bytes(self):
        incoming=Path(self.temp.name)/"official-identical"; folder=incoming/"Objects"/"crate"; folder.mkdir(parents=True)
        first=folder/"crate.glb"; second=folder/"crate2.glb"
        first.write_bytes(b"SAME-BINARY"); second.write_bytes(b"SAME-BINARY")
        digest=am._sha256(first)
        (folder/"manifest.json").write_text(json.dumps({"name":"crate","category":"Objects","versions":[
            {"file":"crate.glb","sha256":digest,"provider":"objaverse","asset_id":"one","search_query":"crate wood","metadata":{"attribution":"A"}},
            {"file":"crate2.glb","sha256":digest,"provider":"objaverse","asset_id":"two","search_query":"crate old","metadata":{"attribution":"B"}},
        ]}))
        fresh=Path(self.temp.name)/"FreshPreserve"
        first_merge=am.merge_library(incoming,fresh)
        self.assertEqual(first_merge["copied"],2)
        manifest=json.loads((fresh/"Objects/crate/manifest.json").read_text())
        self.assertEqual(manifest["version_count"],2)
        self.assertEqual([v["metadata"]["attribution"] for v in manifest["versions"]],["A","B"])
        second_merge=am.merge_library(incoming,fresh)
        self.assertEqual(second_merge["copied"],0)
        self.assertEqual(second_merge["skipped"],2)

    def test_merge_three_way_collision_uses_sequential_version_numbers(self):
        local=Path(self.temp.name)/"chair-local.glb"; local.write_bytes(b"LOCAL-V1")
        am.save_version(source_path=local,query="chair (wooden)",provider="objaverse",kind="3d",asset_id="local-1",metadata={})
        local2=Path(self.temp.name)/"chair-local2.glb"; local2.write_bytes(b"LOCAL-V2")
        am.save_version(source_path=local2,query="chair (alternate)",provider="objaverse",kind="3d",asset_id="local-2",metadata={})
        incoming=Path(self.temp.name)/"three-way"; folder=incoming/"Objects/chair"; folder.mkdir(parents=True)
        official=folder/"chair.glb"; official.write_bytes(b"OFFICIAL-V3")
        (folder/"manifest.json").write_text(json.dumps({"name":"chair","category":"Objects","versions":[{"file":"chair.glb","sha256":am._sha256(official),"metadata":{"origin":"official"}}]}))
        result=am.merge_library(incoming)
        self.assertEqual(result["renamed"],1)
        self.assertEqual((self.root/"Objects/chair/chair.glb").read_bytes(),b"LOCAL-V1")
        self.assertEqual((self.root/"Objects/chair/chair2.glb").read_bytes(),b"LOCAL-V2")
        self.assertEqual((self.root/"Objects/chair/chair3.glb").read_bytes(),b"OFFICIAL-V3")
        manifest=json.loads((self.root/"Objects/chair/manifest.json").read_text())
        self.assertEqual(manifest["version_count"],3)
        self.assertEqual([v["file"] for v in manifest["versions"]],["chair.glb","chair2.glb","chair3.glb"])

    def test_merge_case_only_filename_collision_never_overwrites(self):
        folder=self.root/"Objects/chair"; folder.mkdir(parents=True)
        local=folder/"Chair.glb"; local.write_bytes(b"LOCAL-CASE")
        (folder/"manifest.json").write_text(json.dumps({"name":"chair","category":"Objects","versions":[{"file":"Chair.glb","sha256":am._sha256(local),"metadata":{"origin":"local"}}]}))
        incoming=Path(self.temp.name)/"case-collision"; srcfolder=incoming/"Objects/chair"; srcfolder.mkdir(parents=True)
        official=srcfolder/"chair.glb"; official.write_bytes(b"OFFICIAL-CASE")
        (srcfolder/"manifest.json").write_text(json.dumps({"name":"chair","category":"Objects","versions":[{"file":"chair.glb","sha256":am._sha256(official),"metadata":{"origin":"official"}}]}))
        result=am.merge_library(incoming)
        self.assertEqual(result["renamed"],1)
        self.assertEqual(local.read_bytes(),b"LOCAL-CASE")
        merged=json.loads((folder/"manifest.json").read_text())
        self.assertEqual(merged["version_count"],2)
        self.assertEqual(len({v["file"].casefold() for v in merged["versions"]}),2)

    def test_parenthesized_qualifiers_share_folder_and_versions(self):
        one=Path(self.temp.name)/"one.glb"; one.write_bytes(b"ONE")
        two=Path(self.temp.name)/"two.glb"; two.write_bytes(b"TWO")
        a=am.save_version(source_path=one,query="chair (wooden)",provider="objaverse",kind="3d",asset_id="one",metadata={})
        b=am.save_version(source_path=two,query="chair (metal)",provider="objaverse",kind="3d",asset_id="two",metadata={})
        self.assertEqual(Path(a["relative_path"]).parent.as_posix(),"Objects/chair")
        self.assertEqual(Path(b["relative_path"]).parent.as_posix(),"Objects/chair")
        self.assertEqual(Path(a["relative_path"]).name,"chair.glb")
        self.assertEqual(Path(b["relative_path"]).name,"chair2.glb")
        manifest=json.loads((self.root/"Objects/chair/manifest.json").read_text())
        self.assertEqual(manifest["version_count"],2)




if __name__ == "__main__":
    unittest.main(verbosity=2)






def test_mcaddon_strips_namespaced_mixamo_root_motion_from_every_flat_baked_bone(tmp_path):
    source = tmp_path / 'walker.glb'
    source.write_bytes(b'walker-source')
    destination = tmp_path / 'walker.mcaddon'
    voxels = [{'x': 0, 'y': 0, 'z': 0, 'r': 200, 'g': 120, 'b': 80}]
    character_voxels = [dict(voxels[0], bone='Hips')]
    # Real Mixamo captures preserve the provider-qualified source identity even
    # though the exported bone name used by animation channels is just Hips.
    rig = {'bones': [
        # Real Blockify output has a synthetic wrapper first. It must not shadow
        # the authored Hips locomotion channel merely because its name ends in root.
        {'name': 'cinterforge_root', 'source_name': 'cinterforge_root', 'canonical': 'root', 'parent': None, 'pivot': [0, 0, 0]},
        {'name': 'Hips', 'source_name': 'mixamorig:Hips', 'canonical': 'body', 'parent': 'cinterforge_root', 'pivot': [0, 0, 0]},
        {'name': 'LeftHand', 'source_name': 'mixamorig:LeftHand', 'canonical': 'left_hand', 'parent': 'cinterforge_root', 'pivot': [2, 3, 0]},
    ]}
    character_voxels.append({'x': 1, 'y': 0, 'z': 0, 'r': 220, 'g': 140, 'b': 100, 'bone': 'LeftHand'})
    animations = {
        'walk': {'label': 'Walk', 'animation_length': 1.0, 'bones': {
            'Hips': {'position': {'0': [3, 1, 7], '1': [3, 2, 27]}},
            'LeftHand': {'position': {'0': [7, 5, 9], '1': [9, 6, 31]}},
        }},
    }
    am._write_blockify_mcaddon(
        destination, source=source, source_sha256=am._sha256(source), width=2, height=1, depth=1,
        voxels=voxels, character_voxels=character_voxels, character_rig=rig,
        character_animations=animations,
        behavior_profile=[{'clip':'walk','name':'Walk','kind':'walk','clip_length':1.0,'cycles':1,'hold_seconds':1.0,'speed':0.72}],
        product_name='Walker',
    )
    with zipfile.ZipFile(destination) as addon:
        rp_name = next(name for name in addon.namelist() if name.endswith('_RP.mcpack'))
        rp_path = tmp_path / 'rp.mcpack'; rp_path.write_bytes(addon.read(rp_name))
    with zipfile.ZipFile(rp_path) as rp:
        anims = json.loads(rp.read('animations/walker.animation.json'))['animations']
    walk = anims['animation.cinterforge.walker.walk']
    # X/Z shared Hips travel belongs to the Minecraft entity, never to a clip.
    assert walk['bones']['Hips']['position']['0'] == [0.0, 1.0, 0.0]
    assert walk['bones']['Hips']['position']['1'] == [0.0, 2.0, 0.0]
    assert walk['bones']['LeftHand']['position']['0'] == [4.0, 5.0, 2.0]
    assert walk['bones']['LeftHand']['position']['1'] == [6.0, 6.0, 4.0]


def test_blockbench_animation_override_cannot_restore_loop_or_baked_locomotion(tmp_path):
    source = tmp_path / 'walker.glb'
    source.write_bytes(b'walker-source')
    destination = tmp_path / 'walker.mcaddon'
    voxels = [{'x': 0, 'y': 0, 'z': 0, 'r': 200, 'g': 120, 'b': 80}]
    character_voxels = [dict(voxels[0], bone='Hips'), {'x':1,'y':0,'z':0,'r':220,'g':140,'b':100,'bone':'LeftHand'}]
    rig = {'bones': [
        {'name':'cinterforge_root','source_name':'cinterforge_root','canonical':'root','parent':None,'pivot':[0,0,0]},
        {'name':'Hips','source_name':'mixamorig:Hips','canonical':'body','parent':'cinterforge_root','pivot':[0,0,0]},
        {'name':'LeftHand','source_name':'mixamorig:LeftHand','canonical':'left_hand','parent':'cinterforge_root','pivot':[2,3,0]},
    ]}
    animations = {'walk': {'label':'Walk','animation_length':1.0,'bones': {
        'Hips': {'position': {'0':[3,1,7],'1':[3,2,27]}},
        'LeftHand': {'position': {'0':[7,5,9],'1':[9,6,31]}},
    }}}
    animation_id = 'animation.cinterforge.walker.walk'
    stale_blockbench = {'animations': {'animations': {animation_id: {
        'loop': True, 'animation_length': 1.0, 'bones': {
            'Hips': {'position': {'0':[3,1,7],'1':[3,2,27]}},
            'LeftHand': {'position': {'0':[7,5,9],'1':[9,6,31]}},
        },
    }}}}
    am._write_blockify_mcaddon(
        destination, source=source, source_sha256=am._sha256(source), width=2, height=1, depth=1,
        voxels=voxels, character_voxels=character_voxels, character_rig=rig,
        character_animations=animations,
        behavior_profile=[{'clip':'walk','name':'Walk','kind':'walk','clip_length':1.0,'cycles':1,'hold_seconds':1.0,'speed':0.72}],
        blockbench_override=stale_blockbench, product_name='Walker',
    )
    with zipfile.ZipFile(destination) as addon:
        rp_name = next(name for name in addon.namelist() if name.endswith('_RP.mcpack'))
        rp_data = addon.read(rp_name)
    import io
    with zipfile.ZipFile(io.BytesIO(rp_data)) as rp:
        walk = json.loads(rp.read('animations/walker.animation.json'))['animations'][animation_id]
    assert walk['loop'] is True
    assert walk['bones']['Hips']['position']['0'] == [0.0, 1.0, 0.0]
    assert walk['bones']['Hips']['position']['1'] == [0.0, 2.0, 0.0]
    assert walk['bones']['LeftHand']['position']['0'] == [4.0, 5.0, 2.0]
    assert walk['bones']['LeftHand']['position']['1'] == [6.0, 6.0, 4.0]






def test_animation_assignments_can_be_removed_without_affecting_other_clips(tmp_path, monkeypatch):
    assets = tmp_path / 'Assets'
    monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT', str(assets))
    monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT', str(tmp_path / 'Storage'))
    character = assets / 'Animated' / 'Mixamo' / 'abe'
    idle = assets / 'Animations' / 'idle'
    walk = assets / 'Animations' / 'walk'
    character.mkdir(parents=True); idle.mkdir(parents=True); walk.mkdir(parents=True)
    (character / 'abe.glb').write_bytes(b'glb')
    (idle / 'idle.fbx').write_bytes(b'idle')
    (walk / 'walk.fbx').write_bytes(b'walk')
    (character / 'manifest.json').write_text(json.dumps({'schema':am.SCHEMA,'name':'abe','versions':[{'file':'abe.glb'}]}), encoding='utf-8')
    (idle / 'manifest.json').write_text(json.dumps({'schema':am.SCHEMA,'name':'idle','versions':[{'file':'idle.fbx'}]}), encoding='utf-8')
    (walk / 'manifest.json').write_text(json.dumps({'schema':am.SCHEMA,'name':'walk','versions':[{'file':'walk.fbx'}]}), encoding='utf-8')

    am.add_animation_assignment('Animated/Mixamo/abe','Animations/idle','idle.fbx',name='Idle')
    am.add_animation_assignment('Animated/Mixamo/abe','Animations/walk','walk.fbx',name='Walk')
    am.set_default_animation('Animated/Mixamo/abe','Animations/idle','idle.fbx')
    with pytest.raises(ValueError, match='default Idle animation cannot be removed'):
        am.remove_animation_assignment('Animated/Mixamo/abe','Animations/idle','idle.fbx')
    manifest = am.remove_animation_assignment('Animated/Mixamo/abe','Animations/walk','walk.fbx')
    assert [(row['name'],row['file']) for row in manifest['assigned_animations']] == [('Idle','idle.fbx')]
    assert manifest['default_animation']['file'] == 'idle.fbx'


def test_embedded_animation_enablement_is_persisted_as_exclusions(tmp_path, monkeypatch):
    assets = tmp_path / 'Assets'
    monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT', str(assets))
    monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT', str(tmp_path / 'Storage'))
    folder = assets / 'Animated' / 'Fixed' / 'creature'
    folder.mkdir(parents=True)
    (folder / 'creature.glb').write_bytes(b'glb')
    (folder / 'manifest.json').write_text(json.dumps({'schema':am.SCHEMA,'name':'creature','versions':[{'file':'creature.glb','inspection':{'animation_names':['Idle','Walk']}}]}), encoding='utf-8')

    with pytest.raises(ValueError, match='cannot be removed'):
        am.set_embedded_animation_enabled('Animated/Fixed/creature','Walk',False)
    manifest = am.set_embedded_animation_enabled('Animated/Fixed/creature','Walk',True)
    assert 'disabled_embedded_animations' not in manifest
    manifest = am.set_embedded_animation_enabled('Animated/Fixed/creature','Walk',True)
    assert 'disabled_embedded_animations' not in manifest


def test_version_artifact_ownership_drives_delete_and_excludes_orphans(tmp_path, monkeypatch):
    assets=tmp_path/'Assets'; monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT',str(assets)); monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT',str(tmp_path/'Storage'))
    src=tmp_path/'lamp.glb'; write_glb(src,animated=False,mixamo=False)
    thumb=tmp_path/'lamp.png'; thumb.write_bytes(b'thumb')
    saved=am.save_version(source_path=src,query='lamp',provider='objaverse',kind='3d',asset_id='lamp',metadata={},thumbnail_path=thumb)
    folder=assets/'Objects'/'lamp'; manifest=json.loads((folder/'manifest.json').read_text()); version=manifest['versions'][0]
    assert set(version['artifacts']) == {'source','thumbnail','preview','runtime','blockify','addon','picture','statue','egg','hand','world','chest','blockbench'}
    assert version['artifacts']['source']['file']=='lamp.glb'; assert version['artifacts']['thumbnail']['file']=='lamp.thumb.png'
    orphan=folder/'stale.mcaddon'; orphan.write_bytes(b'orphan')
    snap=am._managed_tree_snapshot(assets)
    assert 'Objects/lamp/stale.mcaddon' not in snap
    am.delete_version('Objects/lamp','lamp.glb'); assert not folder.exists()


def test_merge_copies_owned_generated_artifacts_and_remaps_refs(tmp_path, monkeypatch):
    assets=tmp_path/'Assets'; monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT',str(assets)); monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT',str(tmp_path/'Storage'))
    incoming=tmp_path/'Incoming'; folder=incoming/'Objects'/'crate'; folder.mkdir(parents=True)
    (folder/'crate.glb').write_bytes(b'source'); (folder/'crate.thumb.png').write_bytes(b'thumb'); (folder/'crate.blockify.json').write_text('{}'); (folder/'crate.mcaddon').write_bytes(b'addon')
    version={'file':'crate.glb','sha256':am._sha256(folder/'crate.glb'),'thumbnail_file':'crate.thumb.png','blockify':{'file':'crate.blockify.json','mcaddon_file':'crate.mcaddon','source_sha256':am._sha256(folder/'crate.glb'),'minecraft_statue_entity_identifier':'cinter:crate_statue'}}
    version['artifacts']={'source':{'file':'crate.glb'},'thumbnail':{'file':'crate.thumb.png'},'blockify':{'file':'crate.blockify.json'},'addon':{'file':'crate.mcaddon'},'picture':None,'statue':{'contained_in':'crate.mcaddon','identifier':'cinter:crate_statue'}}
    (folder/'manifest.json').write_text(json.dumps({'schema':am.SCHEMA,'name':'crate','category':'Objects','versions':[version]}))
    am.merge_library(incoming,assets)
    out=json.loads((assets/'Objects'/'crate'/'manifest.json').read_text())['versions'][0]
    assert (assets/'Objects'/'crate'/out['artifacts']['blockify']['file']).is_file()
    assert (assets/'Objects'/'crate'/out['artifacts']['addon']['file']).is_file()
    assert out['blockify']['file']==out['artifacts']['blockify']['file']
    assert out['blockify']['mcaddon_file']==out['artifacts']['addon']['file']


def test_runtime_descriptor_and_preview_are_portable_owned_files(tmp_path, monkeypatch):
    assets=tmp_path/'Assets'; monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT',str(assets)); monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT',str(tmp_path/'Storage'))
    fbx=tmp_path/'idle.fbx'; fbx.write_bytes(b'FBX portable idle')
    saved=am.save_version(source_path=fbx,query='idle',provider='mixamo',kind='animation',asset_id='idle-id',metadata={'title':'Idle'})
    folder=assets/'Animations'/'idle'
    preview=folder/'idle.preview.glb'; preview.write_bytes(b'glTF'+bytes(64))
    am.register_version_artifact('Animations/idle/idle.fbx','preview',preview,metadata={'kind':'babylon-animation-preview','source_sha256':am._sha256(folder/'idle.fbx')})
    manifest=json.loads((folder/'manifest.json').read_text())
    version=manifest['versions'][0]
    runtime=folder/version['artifacts']['runtime']['file']
    assert runtime.is_file()
    runtime_doc=json.loads(runtime.read_text())
    assert runtime_doc['provider']=='mixamo'
    assert runtime_doc['asset_id']=='idle-id'
    owned={p.name for p in am._managed_folder_files(folder)}
    assert {'manifest.json','idle.fbx','idle.preview.glb',runtime.name} <= owned


def test_character_runtime_descriptor_tracks_stable_animation_dependencies(tmp_path, monkeypatch):
    assets=tmp_path/'Assets'; monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT',str(assets)); monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT',str(tmp_path/'Storage'))
    anim=tmp_path/'idle.fbx'; anim.write_bytes(b'idle-dependency')
    am.save_version(source_path=anim,query='idle',provider='mixamo',kind='animation',asset_id='motion-idle',metadata={'title':'Idle'})
    char=tmp_path/'hero.glb'; write_glb(char,animated=False,mixamo=True)
    saved=am.save_version(source_path=char,query='hero',provider='mixamo',kind='3d',asset_id='hero-id',metadata={'title':'Hero'})
    folder=assets/'Animated'/'Mixamo'/'hero'
    manifest=json.loads((folder/'manifest.json').read_text())
    ref=manifest['default_animation']
    assert ref['asset_id']=='motion-idle'
    assert ref['sha256']==am._sha256(assets/'Animations'/'idle'/'idle.fbx')
    runtime=folder/manifest['versions'][0]['artifacts']['runtime']['file']
    doc=json.loads(runtime.read_text())
    assert doc['animation']['default']['asset_id']=='motion-idle'
    assert doc['animation']['assigned'][0]['sha256']==ref['sha256']


def test_merge_repairs_animation_dependency_after_filename_collision(tmp_path, monkeypatch):
    destination=tmp_path/'Assets'; monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT',str(destination)); monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT',str(tmp_path/'Storage'))
    # Existing local animation forces incoming same-name file to be renamed.
    local_anim=destination/'Animations'/'idle'; local_anim.mkdir(parents=True)
    (local_anim/'idle.fbx').write_bytes(b'local-other')
    (local_anim/'manifest.json').write_text(json.dumps({'schema':am.SCHEMA,'name':'idle','category':'Animations','versions':[{'file':'idle.fbx','sha256':am._sha256(local_anim/'idle.fbx'),'provider':'mixamo','kind':'animation','asset_id':'local-id'}]}))
    incoming=tmp_path/'Incoming'; anim_folder=incoming/'Animations'/'idle'; char_folder=incoming/'Animated'/'Mixamo'/'hero'; anim_folder.mkdir(parents=True); char_folder.mkdir(parents=True)
    (anim_folder/'idle.fbx').write_bytes(b'incoming-idle')
    digest=am._sha256(anim_folder/'idle.fbx')
    (anim_folder/'manifest.json').write_text(json.dumps({'schema':am.SCHEMA,'name':'idle','category':'Animations','versions':[{'file':'idle.fbx','sha256':digest,'provider':'mixamo','kind':'animation','asset_id':'motion-idle'}]}))
    (char_folder/'hero.glb').write_bytes(b'hero')
    ref={'folder':'Animations/idle','file':'idle.fbx','name':'Idle','pose_frame':0,'sha256':digest,'provider':'mixamo','kind':'animation','asset_id':'motion-idle'}
    (char_folder/'manifest.json').write_text(json.dumps({'schema':am.SCHEMA,'name':'hero','category':'Animated','subgroup':'Mixamo','versions':[{'file':'hero.glb','sha256':am._sha256(char_folder/'hero.glb'),'provider':'mixamo','kind':'3d','asset_id':'hero'}],'assigned_animations':[ref],'default_animation':ref}))
    am.merge_library(incoming,destination)
    char_manifest=json.loads((destination/'Animated'/'Mixamo'/'hero'/'manifest.json').read_text())
    repaired=char_manifest['default_animation']
    assert repaired['file']!='idle.fbx'
    assert (destination/repaired['folder']/repaired['file']).read_bytes()==b'incoming-idle'
    assert repaired['sha256']==digest


def test_portable_runtime_contract_lists_dependencies_and_fails_when_missing(tmp_path, monkeypatch):
    assets=tmp_path/'Assets'; monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT',str(assets)); monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT',str(tmp_path/'Storage'))
    anim=tmp_path/'idle.fbx'; anim.write_bytes(b'idle-portable')
    am.save_version(source_path=anim,query='idle',provider='mixamo',kind='animation',asset_id='idle-id',metadata={'title':'Idle'})
    char=tmp_path/'hero.glb'; write_glb(char,animated=False,mixamo=True)
    am.save_version(source_path=char,query='hero',provider='mixamo',kind='3d',asset_id='hero-id',metadata={'title':'Hero'})
    folder=assets/'Animated'/'Mixamo'/'hero'; manifest=json.loads((folder/'manifest.json').read_text()); version=manifest['versions'][0]
    runtime=folder/version['artifacts']['runtime']['file']; doc=json.loads(runtime.read_text())
    assert doc['dependencies'] and doc['dependencies'][0]['required_for_ui'] is True
    assert doc['dependencies'][0]['asset_id']=='idle-id'
    assert am.validate_library_portability(assets)['ok'] is True
    (assets/doc['dependencies'][0]['folder']/doc['dependencies'][0]['file']).unlink()
    report=am.validate_library_portability(assets)
    assert report['ok'] is False
    assert any('dependency:' in issue for row in report['problems'] for issue in row['issues'])


def test_gltf_external_dependencies_are_owned_rewritten_and_survive_merge(tmp_path, monkeypatch):
    assets=tmp_path/'Assets'; monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT',str(assets)); monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT',str(tmp_path/'Storage'))
    source_dir=tmp_path/'src'; source_dir.mkdir(); (source_dir/'mesh.bin').write_bytes(b'buffer'); (source_dir/'albedo.png').write_bytes(b'png')
    gltf=source_dir/'lamp.gltf'; gltf.write_text(json.dumps({'asset':{'version':'2.0'},'buffers':[{'uri':'mesh.bin','byteLength':6}],'images':[{'uri':'albedo.png'}]}))
    am.save_version(source_path=gltf,query='lamp',provider='objaverse',kind='3d',asset_id='lamp-id',metadata={'title':'Lamp'})
    folder=assets/'Objects'/'lamp'; manifest=json.loads((folder/'manifest.json').read_text()); version=manifest['versions'][0]
    assert len(version['portable_files'])==2
    saved_doc=json.loads((folder/version['file']).read_text())
    saved_uris={saved_doc['buffers'][0]['uri'],saved_doc['images'][0]['uri']}
    assert saved_uris=={row['file'] for row in version['portable_files']}
    assert am.validate_library_portability(assets)['ok'] is True
    incoming=tmp_path/'Incoming'; shutil.copytree(assets,incoming)
    destination=tmp_path/'Dest'; am.merge_library(incoming,destination)
    out_folder=destination/'Objects'/'lamp'; out=json.loads((out_folder/'manifest.json').read_text())['versions'][0]
    merged_doc=json.loads((out_folder/out['file']).read_text()); merged_uris={merged_doc['buffers'][0]['uri'],merged_doc['images'][0]['uri']}
    assert merged_uris=={row['file'] for row in out['portable_files']}
    assert all((out_folder/row['file']).is_file() for row in out['portable_files'])
    assert am.validate_library_portability(destination)['ok'] is True


def test_blockify_addon_current_requires_embedded_exporter_marker(tmp_path):
    source = tmp_path / 'Pirate.glb'
    source.write_bytes(b'pirate')
    addon = tmp_path / 'Pirate.mcaddon'
    am._write_blockify_mcaddon(
        addon,
        source=source,
        source_sha256=am._sha256(source),
        width=1,
        height=1,
        depth=1,
        voxels=[{'x':0,'y':0,'z':0,'r':100,'g':100,'b':100}],
    )
    assert am.blockify_addon_is_current(addon) is True

    # Rebuild one nested pack with the SAME manifest/version but remove the
    # exporter marker. Numeric pack-version equality must not make stale bytes
    # look current.
    with zipfile.ZipFile(addon) as outer:
        outer_files = {name: outer.read(name) for name in outer.namelist()}
    rp_name = next(name for name in outer_files if name.endswith('_RP.mcpack'))
    with zipfile.ZipFile(io.BytesIO(outer_files[rp_name])) as rp:
        rp_files = {name: rp.read(name) for name in rp.namelist() if name != 'cinterforge_export.json'}
    rebuilt_rp = io.BytesIO()
    with zipfile.ZipFile(rebuilt_rp, 'w', compression=zipfile.ZIP_DEFLATED) as rp:
        for name, data in rp_files.items():
            rp.writestr(name, data)
    outer_files[rp_name] = rebuilt_rp.getvalue()
    with zipfile.ZipFile(addon, 'w', compression=zipfile.ZIP_DEFLATED) as outer:
        for name, data in outer_files.items():
            outer.writestr(name, data)

    assert am.blockify_addon_is_current(addon) is False


def test_transport_bundle_is_byte_transport_even_with_legacy_manifest_gap(tmp_path, monkeypatch):
    assets=tmp_path/'Assets'; monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT',str(assets)); monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT',str(tmp_path/'Storage'))
    source_dir=tmp_path/'src-broken'; source_dir.mkdir(); (source_dir/'mesh.bin').write_bytes(b'buffer')
    gltf=source_dir/'box.gltf'; gltf.write_text(json.dumps({'asset':{'version':'2.0'},'buffers':[{'uri':'mesh.bin','byteLength':6}]}))
    am.save_version(source_path=gltf,query='box',provider='objaverse',kind='3d',asset_id='box-id',metadata={})
    folder=assets/'Objects'/'box'; manifest=json.loads((folder/'manifest.json').read_text()); dep=manifest['versions'][0]['portable_files'][0]['file']; (folder/dep).unlink()
    index=am._build_transport_bundles(assets,tmp_path/'Transport')
    assert 'Objects/box/manifest.json' in index['files']
    assert 'Objects/box/box.gltf' in index['files']
    assert f'Objects/box/{dep}' not in index['files']


def test_manifest_portability_guard_preserves_minecraft_slash_commands():
    manifest = {
        'versions': [{'blockify': {'minecraft_commands': {
            'statue': '/give @s cinter:troll_statue',
            'summon': '/summon cinter:troll_statue ~ ~ ~',
        }}}]
    }
    am._normalize_legacy_manifest_paths(manifest)
    am._validate_manifest_relative_paths(manifest)
    commands = manifest['versions'][0]['blockify']['minecraft_commands']
    assert commands['statue'] == '/give @s cinter:troll_statue'
    assert commands['summon'] == '/summon cinter:troll_statue ~ ~ ~'


def test_manifest_portability_guard_still_rejects_real_absolute_paths():
    manifest = {'versions': [{'file': '/Users/pete/asset.glb'}]}
    try:
        am._validate_manifest_relative_paths(manifest)
    except ValueError as exc:
        assert 'absolute filesystem path' in str(exc)
    else:
        raise AssertionError('absolute filesystem path was accepted')






def test_blockbench_roundtrip_owns_override_and_rebuilds_exact_bedrock_geometry(tmp_path, monkeypatch):
    assets = tmp_path / 'Assets'
    monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT', str(assets))
    monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT', str(tmp_path / 'Storage'))
    folder = assets / 'Objects' / 'troll'
    folder.mkdir(parents=True)
    source = folder / 'Troll.glb'
    source.write_bytes(b'old-objaverse-troll')
    (folder / 'Troll.blockify.json').write_text(json.dumps({
        'schema':'cinterforge-blockify-v1','source_file':'Troll.glb',
        'width':2,'height':3,'depth':2,'resolution':16,
        'voxels':[{'x':0,'y':0,'z':0,'r':70,'g':120,'b':60,'samples':1}],
    }), encoding='utf-8')
    (folder / 'manifest.json').write_text(json.dumps({
        'schema_version':3,'name':'Troll','folder':'Objects/troll','category':'Objects',
        'versions':[{'file':'Troll.glb','provider':'objaverse','kind':'3d','blockify':{
            'file':'Troll.blockify.json','width':2,'height':3,'depth':2,'resolution':16,
        }}],
    }), encoding='utf-8')

    session = am._blockbench_resource_session('Objects/troll', 'Troll.glb', product_name='Troll')
    assert session['animated'] is False
    assert session['geometry']['minecraft:geometry']
    assert session['texture_data_url'].startswith('data:image/png;base64,')
    edited = json.loads(json.dumps(session['geometry']))
    edited['minecraft:geometry'][0]['description']['visible_bounds_width'] = 99
    result = am.save_blockbench_override(
        'Objects/troll', 'Troll.glb', geometry=edited,
        animations=session['animations'], texture_data_url=session['texture_data_url'], product_name='Troll',
    )
    assert result['blockbench_file'] == 'Troll.blockbench.json'
    assert (folder / 'Troll.blockbench.json').is_file()
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    version = manifest['versions'][0]
    assert version['blockify']['blockbench_file'] == 'Troll.blockbench.json'
    assert version['artifacts']['blockbench']['file'] == 'Troll.blockbench.json'

    addon = folder / version['blockify']['mcaddon_file']
    with zipfile.ZipFile(addon) as outer:
        rp_name = next(name for name in outer.namelist() if name.lower().endswith('_rp.mcpack'))
        import io
        with zipfile.ZipFile(io.BytesIO(outer.read(rp_name))) as rp:
            geo_name = next(name for name in rp.namelist() if name.startswith('models/entity/') and name.endswith('_statue.geo.json'))
            geo = json.loads(rp.read(geo_name).decode('utf-8'))
    assert geo['minecraft:geometry'][0]['description']['visible_bounds_width'] == 99


def test_transport_bundle_includes_raw_rpg_namespace(tmp_path, monkeypatch):
    assets=tmp_path/'Assets'; monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT',str(assets)); monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT',str(tmp_path/'Storage'))
    # Presence of a managed manifest exercises the real mixed Assets tree path,
    # where RPG must not disappear merely because managed library content exists.
    folder=assets/'Objects'/'crate'; folder.mkdir(parents=True)
    model=folder/'crate.glb'; model.write_bytes(b'CRATE')
    (folder/'manifest.json').write_text(json.dumps({'name':'crate','category':'Objects','versions':[{'file':'crate.glb','sha256':am._sha256(model),'metadata':{}}]}))
    rpg=assets/'RPG'/'util'; rpg.mkdir(parents=True)
    hp=rpg/'HPBar.glb'; hp.write_bytes(b'RPG-HP')
    (assets/'RPG'/'assets.json').write_text('{"rpg":true}')

    transport=tmp_path/'Transport'
    index=am._build_transport_bundles(assets,transport)
    assert 'RPG/util/HPBar.glb' in index['files']
    assert 'RPG/assets.json' in index['files']
    assert any(row.get('root')=='RPG' for row in index['bundles'])

    restored=tmp_path/'Restored'
    am._extract_transport_bundles(transport,restored)
    assert (restored/'RPG/util/HPBar.glb').read_bytes()==b'RPG-HP'
    assert (restored/'RPG/assets.json').read_text()=='{"rpg":true}'


def test_authoritative_snapshot_tracks_rpg_with_managed_assets(tmp_path):
    root=tmp_path/'Assets'; managed=root/'Objects'/'crate'; managed.mkdir(parents=True)
    model=managed/'crate.glb'; model.write_bytes(b'CRATE')
    (managed/'manifest.json').write_text(json.dumps({'name':'crate','category':'Objects','versions':[{'file':'crate.glb','sha256':am._sha256(model),'metadata':{}}]}))
    rpg=root/'RPG'; rpg.mkdir(); (rpg/'assets.json').write_text('RPG')
    snapshot=am._authoritative_tree_snapshot(root)
    assert 'Objects/crate/manifest.json' in snapshot
    assert 'Objects/crate/crate.glb' in snapshot
    assert 'RPG/assets.json' in snapshot


def test_download_overlay_updates_rpg_fixed_paths_and_preserves_local_only(tmp_path):
    incoming=tmp_path/'Incoming'; destination=tmp_path/'Destination'
    (incoming/'RPG/util').mkdir(parents=True); (destination/'RPG/util').mkdir(parents=True)
    (incoming/'RPG/util/HPBar.glb').write_bytes(b'NEW')
    (incoming/'RPG/assets.json').write_text('REMOTE')
    (destination/'RPG/util/HPBar.glb').write_bytes(b'OLD')
    (destination/'RPG/local-only.txt').write_text('KEEP')
    result=am._overlay_authoritative_tree(incoming,destination)
    assert result['updated']==1
    assert result['copied']==1
    assert (destination/'RPG/util/HPBar.glb').read_bytes()==b'NEW'
    assert (destination/'RPG/assets.json').read_text()=='REMOTE'
    assert (destination/'RPG/local-only.txt').read_text()=='KEEP'


def test_initial_reconcile_preserves_local_divergence_without_namespace_special_case(tmp_path, monkeypatch):
    local=tmp_path/'Local'; remote=tmp_path/'Remote'; state=tmp_path/'state.json'
    (local/'RPG').mkdir(parents=True); (remote/'RPG').mkdir(parents=True)
    (local/'RPG/assets.json').write_text('LOCAL')
    (remote/'RPG/assets.json').write_text('REMOTE')
    monkeypatch.setattr(am,'_sync_state_path',lambda: state)
    result=am._reconcile_official(remote,local)
    assert result['initial'] is True
    assert result['conflicts'] == []
    assert (local/'RPG/assets.json').read_text() == 'LOCAL'


def test_build_publish_never_deletes_remote_assets(tmp_path, monkeypatch):
    root=tmp_path/'Assets'
    (root/'Objects').mkdir(parents=True)
    (root/'Objects'/'shared.glb').write_bytes(b'SHARED')
    art=root/'User'/'Art Department'; art.mkdir(parents=True)
    (art/'kevin.glb').write_bytes(b'KEVIN')
    calls=[]
    def fake_run(mode, local, **kwargs):
        calls.append((mode, Path(local), kwargs))
        return 'mocked'
    monkeypatch.setattr(am,'assets_root',lambda: root)
    monkeypatch.setattr(am,'_using_linux_cloudflare_simulation',lambda: False)
    monkeypatch.setattr(am,'_run_cloudflare',fake_run)
    monkeypatch.setattr(am,'_write_sync_state',lambda snapshot: None)
    monkeypatch.setattr(am,'_cloudflare_prefix',lambda: 'assets')
    monkeypatch.setattr(am,'_cloudflare_provider',lambda: 'test-provider')

    result=am.publish_official()

    assert result['ok'] is True
    assert len(calls)==2
    assert calls[0][0]=='upload-sync'
    assert calls[0][1]==root.resolve()
    assert calls[0][2]['no_delete'] is True
    assert calls[0][2].get('prefix') is None
    assert calls[1][0]=='upload-sync'
    assert calls[1][2]['no_delete'] is True
    assert calls[1][2]['prefix']=='assets'
    assert result['upload']['remote_deletion_allowed'] is False

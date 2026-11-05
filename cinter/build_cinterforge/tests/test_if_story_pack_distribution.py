from __future__ import annotations
import json,tempfile,unittest
from pathlib import Path
from cinter.build_cinterforge.interactiveFiction import build_if_story_pack_bundle as bundle
class StoryPackDistributionTests(unittest.TestCase):
    def _starter(self,root:Path):
        for name in ('Runtime','Style','Media'):
            (root/name).mkdir(parents=True,exist_ok=True); (root/name/'shared.txt').write_text('shared')
        (root/'ifplayer.html').write_text('shared player')
    def _pack(self,root:Path,sid:str,starter:Path):
        p=root/sid/'Play'
        for name in ('Runtime','Style','Media'):
            (p/name).mkdir(parents=True,exist_ok=True); (p/name/'shared.txt').write_text('shared')
        (p/'index.html').write_text('story player')
        (p/'Story').mkdir(); (p/'Story/story.dat').write_text(sid)
    def test_individual_delta_archives_omit_shared_runtime_and_reconstruct(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td); starter=base/'starter'; src=base/'packs'; out=base/'out'; dst=base/'installed'
            self._starter(starter)
            ids=['STORY-Dracula','STORY-Zork-I-The-Great-Underground-Empire']
            for sid in ids:self._pack(src,sid,starter)
            (src/'manifest.json').write_text(json.dumps({'packs':ids}))
            result=bundle.build(src,starter,out)
            self.assertEqual(result['packs'],2)
            self.assertTrue((out/'manifest.json').is_file())
            self.assertTrue(all((out/f'{sid}.tar.gz').is_file() for sid in ids))
            self.assertTrue(all(row['shared_files_omitted']>=3 for row in result['archives']))
            bundle.install(out,dst,starter)
            for sid in ids:
                self.assertEqual((dst/sid/'Play/Runtime/shared.txt').read_text(),'shared')
                self.assertEqual((dst/sid/'Play/Story/story.dat').read_text(),sid)
                self.assertFalse((dst/sid/'Assets').exists())

    def test_story_delta_prunes_generated_top_level_runtime_before_scanning(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td); starter=base/'starter'; src=base/'packs'; out=base/'out'; dst=base/'installed'
            self._starter(starter)
            sid='STORY-Dracula'
            self._pack(src,sid,starter)
            (src/'manifest.json').write_text(json.dumps({'packs':[sid]}))

            project=src/sid
            (project/'Source').mkdir()
            (project/'Source/story.ni').write_text('authored')
            (project/'.DS_Store').write_text('finder metadata')
            (project/'__pycache__').mkdir()
            (project/'__pycache__/bad.pyc').write_bytes(b'cache')
            recursive=project/'Runtime/CodeWorkspace/Project/Runtime/CodeWorkspace/Project'
            recursive.mkdir(parents=True)
            (recursive/'must-not-ship.txt').write_text('generated')

            bundle.build(src,starter,out)
            bundle.install(out,dst,starter)

            installed=dst/sid
            self.assertEqual((installed/'Source/story.ni').read_text(),'authored')
            self.assertTrue((installed/'Play/Runtime/shared.txt').is_file())
            self.assertFalse((installed/'Runtime').exists())
            self.assertFalse((installed/'.DS_Store').exists())
            self.assertFalse((installed/'__pycache__').exists())
    def test_series_project_distributes_complete_authored_tree(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td); starter=base/'starter'; src=base/'projects'; out=base/'out'; dst=base/'installed'
            self._starter(starter)

            runnable='STORY-Dracula'
            self._pack(src,runnable,starter)
            (src/'manifest.json').write_text(json.dumps({'packs':[runnable]}))

            series=src/'STORY-Frobozz'
            (series/'Project').mkdir(parents=True)
            (series/'Project/metaproject.json').write_text(json.dumps({
                'schema':'cinterforge.if.project.v1',
                'project_type':'Series',
                'stories':['STORY-Dracula'],
            }))
            (series/'Source/frobozz.inform/Source').mkdir(parents=True)
            (series/'Source/frobozz.inform/Source/story.ni').write_text('Frobozz source')
            (series/'Data/map').mkdir(parents=True)
            (series/'Data/map/map.json').write_text('{"rooms": []}')
            (series/'Data/reference').mkdir(parents=True)
            (series/'Data/reference/Maps.zip').write_bytes(b'maps')
            (series/'Play/Runtime').mkdir(parents=True)
            (series/'Play/Runtime/series-runtime.txt').write_text('Frobozz runtime')
            # Top-level Runtime is generated authoring/session state and may
            # recursively contain another Project workspace. It must never ship.
            (series/'Runtime/CodeWorkspace/Project/Runtime/CodeWorkspace/Project').mkdir(parents=True)
            (series/'Runtime/CodeWorkspace/Project/generated.txt').write_text('must not ship')

            bundle.build(src,starter,out)
            manifest=json.loads((out/'manifest.json').read_text())
            self.assertEqual(manifest['schema'],'cinterforge.if.story-pack-deltas.v3')
            self.assertEqual(manifest['series'][0]['archive'],'STORY-Frobozz.series.tar.gz')

            bundle.install(out,dst,starter)
            installed=dst/'STORY-Frobozz'
            self.assertTrue((installed/'Project/metaproject.json').is_file())
            self.assertEqual((installed/'Source/frobozz.inform/Source/story.ni').read_text(),'Frobozz source')
            self.assertTrue((installed/'Data/map/map.json').is_file())
            self.assertTrue((installed/'Data/reference/Maps.zip').is_file())
            self.assertEqual((installed/'Play/Runtime/series-runtime.txt').read_text(),'Frobozz runtime')
            self.assertFalse((installed/'Runtime').exists())
    def test_generated_manifest_is_authoritative(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td); starter=base/'starter'; src=base/'packs'; out=base/'out'; self._starter(starter)
            ids=['STORY-Zork-II-The-Wizard-of-Frobozz']
            for sid in ids:self._pack(src,sid,starter)
            (src/'manifest.json').write_text(json.dumps({'packs':ids}))
            self.assertEqual(bundle.build(src,starter,out)['archives'][0]['story_id'],ids[0])
if __name__=='__main__':unittest.main()

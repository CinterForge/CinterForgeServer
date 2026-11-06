import json, struct
from pathlib import Path

ROOT=Path(__file__).resolve().parents[6]
TG=ROOT/'Builds'/'InteractiveFiction'/'Assets'/'TestingGrounds'

def _glb_bounds(path: Path):
    data=path.read_bytes()
    assert data[:4]==b'glTF'
    chunk_len, chunk_type=struct.unpack_from('<II',data,12)
    assert chunk_type==0x4E4F534A
    doc=json.loads(data[20:20+chunk_len].decode('utf-8').rstrip('\x00 '))
    mins=[]; maxs=[]
    for a in doc.get('accessors',[]):
        if a.get('type')=='VEC3' and len(a.get('min',[]))==3:
            mins.append(a['min']); maxs.append(a['max'])
    assert mins
    return [min(v[i] for v in mins) for i in range(3)], [max(v[i] for v in maxs) for i in range(3)]



def test_runtime_spawns_at_authored_intersection_and_uses_meter_scale():
    runtime=(ROOT/'CinterForgeServer'/'cinter'/'ifplayer'/'Runtime'/'Engine'/'Test'/'CITestRegressionWorld.js').read_text()
    assert 'blockSize:1,' in runtime
    assert "authoredMarker('player-spawn')" in runtime
    assert "authoredMarker('player-look-target')" in runtime
    assert "Testing Grounds authored spawn/facing applied" in runtime
    assert 'sourcePoint(0,0,-14)' not in runtime





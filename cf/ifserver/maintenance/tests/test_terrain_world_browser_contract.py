from copy import deepcopy
from cinter.ifserver.data.world_data import _classify_terrain_payload


def _payload(names):
    return {"categories":[{"id":"object","name":"Object"}],"records":{f"object:{i}":{"id":f"object:{i}","name":name,"category":"object"} for i,name in enumerate(names)}}


def test_world_browser_does_not_infer_terrain_from_asset_or_object_names():
    payload,_=_classify_terrain_payload(_payload(["granite wall","wooden ladder","mountainrange","Outer Gate","Castle","brass key"]))
    assert {record["category"] for record in payload["records"].values()} == {"object"}
    assert payload["categories"][0]["id"] == "terrain"


def test_world_browser_preserves_explicit_authored_terrain():
    payload=_payload(["Castle", "Outer Gate"])
    payload["records"]["object:0"]["category"]="terrain"
    result,_=_classify_terrain_payload(deepcopy(payload))
    assert result["records"]["object:0"]["category"] == "terrain"
    assert result["records"]["object:1"]["category"] == "object"


def test_world_browser_does_not_reclassify_explicit_categories():
    payload=_payload(["Door", "Tower"])
    payload["records"]["object:0"]["category"]="terrain"
    payload["records"]["object:1"]["category"]="portal"
    result,_=_classify_terrain_payload(deepcopy(payload))
    assert result["records"]["object:0"]["category"] == "terrain"
    assert result["records"]["object:1"]["category"] == "portal"

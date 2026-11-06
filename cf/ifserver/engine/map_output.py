# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Produces the canonical Interactive Fiction graph and derived map/output artifacts.
# This is the high-level output side of the engine: it combines static structure, traversal evidence, and metadata.
# Generated maps and presentation files remain derived from canonical graph state rather than becoming authority.
# =============================================================================

"""Coordinate Interactive Fiction graph construction, traversal startup/resume, static presentation staging, and final map artifacts.

Architecture notes:
- Canonical solver/runtime state remains the source of truth.
- Persisted references should remain portable and relative to the story output tree.
- Presentation data may describe state but must never become a second mutable model.
- Authoritative VM mutation stays on the designated single-writer traversal path.
"""

from __future__ import annotations

# Purpose: Handle action direction for this operation.
def _action_direction(action: str) -> str | None:
    """Handle action direction for this stage of the Interactive Fiction pipeline."""
    words = re.findall(r"[a-z]+", str(action or "").casefold())
    if not words:
        return None
    aliases = {"n": "north", "s": "south", "e": "east", "w": "west",
               "ne": "northeast", "nw": "northwest", "se": "southeast", "sw": "southwest",
               "u": "up", "d": "down"}
    head = aliases.get(words[0], words[0])
    return head if head in _SPATIAL_DIRECTION_VECTORS else None


def _stationary_inventory_command(action: str) -> bool:
    """Identify inventory transfers whose parser semantics preserve location.

    This is intentionally narrower than "non-direction command": CinterForge
    games can move through ENTER/CLIMB, magic words, vehicles, WAIT-driven
    mechanics, and puzzle actions.  GET/TAKE/DROP object transfers are safe to
    propagate structurally, except movement-like GET IN/ON/OFF forms.
    """
    words = re.findall(r"[a-z]+", str(action or "").casefold())
    if len(words) < 2 or words[0] not in {"get", "take", "drop"}:
        return False
    return words[1] not in {"in", "into", "inside", "on", "onto", "off", "out", "up", "down"}


# Purpose: Build one deterministic integer-grid dungeon model.
def derive_dungeon_map(graph: dict[str, Any]) -> dict[str, Any]:
    """Build one deterministic integer-grid dungeon model.

    This is deliberately *not* a force/Graphviz layout.  Cardinal exits request
    adjacent grid cells, up/down change discrete levels, collisions are resolved
    locally, and non-spatial exits never pull unrelated rooms together.  Every
    renderer consumes these exact logical coordinates.
    """
    semantic = graph.get("semantic") or semantic_graph_view(graph)
    room_nodes = {str(n.get("id")): n for n in semantic.get("nodes", []) if n.get("type") == "room"}
    exits = [e for e in semantic.get("edges", []) if e.get("type") == "exit" and str(e.get("from")) in room_nodes and str(e.get("to")) in room_nodes]
    adjacency: dict[str, list[tuple[str, str | None, dict[str, Any]]]] = {rid: [] for rid in room_nodes}
    for edge in exits:
        a,b=str(edge.get("from")),str(edge.get("to"))
        d=_action_direction(str(edge.get("action") or ""))
        adjacency[a].append((b,d,edge)); adjacency[b].append((a,None,edge))

    # Connected components are placed independently with a generous X offset.
    unseen=set(room_nodes); components=[]
    while unseen:
        seed=min(unseen, key=lambda rid:(str(room_nodes[rid].get("name") or rid).casefold(),rid))
        q=deque([seed]); unseen.remove(seed); comp=[]
        while q:
            r=q.popleft(); comp.append(r)
            for n,_,_ in adjacency.get(r,[]):
                if n in unseen: unseen.remove(n); q.append(n)
        components.append(comp)

    positions: dict[str,list[int]]={}; conflicts=[]; component_offset=0
    occupied: dict[tuple[int,int,int],str]={}
    # x,z cardinal vectors; y is level.
    dv={"north":(0,0,-1),"south":(0,0,1),"east":(1,0,0),"west":(-1,0,0),
        "northeast":(1,0,-1),"northwest":(-1,0,-1),"southeast":(1,0,1),"southwest":(-1,0,1),
        "up":(0,1,0),"down":(0,-1,0),"in":(0,0,0),"out":(0,0,0)}

    # Purpose: Handle nearest free for this operation.
    def nearest_free(wanted: tuple[int,int,int], direction: str|None, comp_index:int) -> tuple[int,int,int]:
        """Handle nearest free for this stage of the Interactive Fiction pipeline."""
        if wanted not in occupied: return wanted
        x,y,z=wanted
        # Keep level fixed. Expand orthogonally first, then rings. This routes
        # conflicting topology without globally distorting already placed rooms.
        candidates=[]
        if direction in {"north","south"}: candidates += [(x+i,y,z) for i in (-1,1,-2,2,-3,3)]
        elif direction in {"east","west"}: candidates += [(x,y,z+i) for i in (-1,1,-2,2,-3,3)]
        for radius in range(1,18):
            for dx in range(-radius,radius+1):
                for dz in (-radius,radius): candidates.append((x+dx,y,z+dz))
            for dz in range(-radius+1,radius):
                for dx in (-radius,radius): candidates.append((x+dx,y,z+dz))
        for c in candidates:
            if c not in occupied: return c
        return (x+50+comp_index*10,y,z)

    for ci,comp in enumerate(components):
        comp_set=set(comp)
        seed=min(comp, key=lambda rid:(str(room_nodes[rid].get("name") or rid).casefold(),rid))
        root=(component_offset,0,0); positions[seed]=list(root); occupied[root]=seed
        q=deque([seed])
        while q:
            src=q.popleft(); sx,sy,sz=positions[src]
            # Directional edges before non-spatial topology.
            nbrs=sorted(adjacency.get(src,[]), key=lambda t:(t[1] is None, str(t[1]), str(room_nodes.get(t[0],{}).get("name") or t[0])))
            for dst,direction,edge in nbrs:
                if dst not in comp_set or dst in positions: continue
                # Reverse adjacency entries have direction None. If the forward
                # edge points dst->src, infer the opposite direction.
                actual=direction
                if actual is None:
                    for n,d,e2 in adjacency.get(dst,[]):
                        if n==src and d:
                            opposite={"north":"south","south":"north","east":"west","west":"east","northeast":"southwest","northwest":"southeast","southeast":"northwest","southwest":"northeast","up":"down","down":"up"}
                            actual=opposite.get(d)
                            break
                if actual in dv and actual not in {"in","out"}:
                    dx,dy,dz=dv[actual]; wanted=(sx+dx,sy+dy,sz+dz)
                else:
                    # Dynamic/non-directional connection: nearby, same level.
                    wanted=(sx+1,sy,sz+1)
                chosen=nearest_free(wanted,actual,ci)
                if chosen!=wanted:
                    conflicts.append({"from":src,"to":dst,"action":edge.get("action"),"requested":list(wanted),"placed":list(chosen),"resolution":"local-grid-reroute"})
                positions[dst]=list(chosen); occupied[chosen]=dst; q.append(dst)
        # Any isolated leftovers get a clean local grid.
        leftovers=[r for r in comp if r not in positions]
        for j,rid in enumerate(leftovers):
            wanted=(component_offset+(j%8),0,3+(j//8)); chosen=nearest_free(wanted,None,ci)
            positions[rid]=list(chosen); occupied[chosen]=rid
        xs=[positions[r][0] for r in comp]
        component_offset=max(xs)+6 if xs else component_offset+6

    # Keep the traversal-derived integer grid intact for the 3D map.  Cardinal
    # and diagonal exits therefore preserve their literal spatial relationship:
    # E/W change X, N/S change Z, diagonals change both, and U/D change level.
    # The canonical SVG may continue using Graphviz independently; Graphviz is
    # intentionally not allowed to overwrite the dungeon-map X/Z coordinates.

    logistics=graph.get("logistics", {})
    found_rooms = _observed_static_room_ids(graph)
    room_roles = classify_room_roles(graph, observed=found_rooms)
    rooms=[]
    for rid,node in room_nodes.items():
        pos = positions.get(rid, [0, 0, 0])

        # Exact source-room identity owns the human room label. Runtime observation
        # can leave node["name"] carrying a normalized/lower-case parser label, or
        # even a stale object label captured before K1_room classification. Once the
        # Inform compiler has identified the object as a room, source_room_name (and
        # then matched_room_name) is the authoritative presentation name.
        name = str(
            node.get("source_room_name")
            or node.get("matched_room_name")
            or node.get("name")
            or rid
        )
        cache=_cache_for_room(logistics,name)
        items = _map_room_object_names(graph, name, rid)
        role_info = room_roles.get(rid) or {"role":"ordinary"}
        role_name = str(role_info.get("role") or "ordinary")
        discovered = rid in found_rooms or int(node.get("state_count") or 0) > 0
        if bool(role_info.get("orphaned_flag")) or role_name == "orphaned":
            map_state = "orphaned"
        elif bool(role_info.get("portal_room")):
            map_state = "portal"
        elif bool(role_info.get("maze_like")) or role_name == "maze":
            map_state = "maze"
        elif discovered and role_name == "edge":
            map_state = "edge"
        elif discovered and role_name == "progression":
            map_state = "frontier"
        elif discovered and role_name == "completed":
            map_state = "completed"
        elif discovered:
            map_state = "visited"
        else:
            map_state = "unvisited"
        objects=[]
        for item_name in items:
            item_role = str(_object_role_for_name(graph, item_name) or "object")
            item_role = {"fluid":"liquid","portal_candidate":"portal","edible":"food"}.get(item_role,item_role)
            objects.append({
                "id": _normalized_object_name(item_name),
                "name": item_name,
                "role": item_role,
                "color": object_type_color(item_role),
            })
        # Runtime object:N is a compiler-instance address, not durable room
        # identity.  Inform source topology supplies source_room_symbol from the
        # K1_room catalog; carry it beside the runtime id so authored spatial
        # state can survive recompilation without being attached to whichever
        # room later inherits the same object number.
        canonical_room_id = str(node.get("source_room_symbol") or rid).strip()

        rooms.append({
            "id":rid,"canonical_room_id":canonical_room_id,"name":name,"position":pos,"layer":int(pos[1]),
            "state_count":node.get("state_count",0),"stash":bool(cache),
            "cache_id":cache.get("cache_id") if cache else None,"items":items,
            "objects":objects,"room_role":role_name,"map_state":map_state,
            "map_color":ROOM_MAP_COLORS.get(map_state,ROOM_MAP_COLORS["unvisited"]),
        })
    layers={}
    for r in rooms: layers.setdefault(int(r["layer"]),[]).append(r["id"])
    portal_edge_keys = {
        (str(edge.get("from") or ""), str(edge.get("to") or ""), str(edge.get("action") or "").casefold().strip())
        for edge in graph.get("edges", [])
        if edge.get("type") == "structural_exit" and (str(edge.get("via_portal") or edge.get("portal_id") or "").strip() or bool(edge.get("portal_required")))
    }
    connections=[]
    for edge in exits:
        a,b=str(edge.get("from")),str(edge.get("to")); d=_action_direction(str(edge.get("action") or ""))
        action = str(edge.get("action") or "")
        is_portal = (a,b,action.casefold().strip()) in portal_edge_keys
        connections.append({"from":a,"to":b,"action":edge.get("action"),"direction":d,"vertical":d in {"up","down"},"spatially_constrained":d is not None,"portal":is_portal,"color":ROOM_MAP_COLORS["portal"] if is_portal else None,"from_position":positions.get(a,[0,0,0]),"to_position":positions.get(b,[0,0,0])})
    return {"schema":"cinterforge.if.dungeon_map.v3","generated_at":datetime.now(timezone.utc).isoformat(),"story_id":graph.get("story_id"),"coordinate_system":{"x":"east(+)/west(-)","y":"discrete level up(+)/down(-)","z":"south(+)/north(-)","units":"integer-room-grid"},"rooms":rooms,"layers":[{"level":k,"rooms":v} for k,v in sorted(layers.items(),reverse=True)],"connections":connections,"spatial_conflicts":conflicts,"component_count":len(components),"logistics":logistics}


_GLYPH_5X7 = {
    "A": ["01110","10001","10001","11111","10001","10001","10001"],
    "B": ["11110","10001","10001","11110","10001","10001","11110"],
    "C": ["01111","10000","10000","10000","10000","10000","01111"],
    "D": ["11110","10001","10001","10001","10001","10001","11110"],
    "E": ["11111","10000","10000","11110","10000","10000","11111"],
    "F": ["11111","10000","10000","11110","10000","10000","10000"],
    "G": ["01111","10000","10000","10111","10001","10001","01111"],
    "H": ["10001","10001","10001","11111","10001","10001","10001"],
    "I": ["11111","00100","00100","00100","00100","00100","11111"],
    "J": ["00111","00010","00010","00010","10010","10010","01100"],
    "K": ["10001","10010","10100","11000","10100","10010","10001"],
    "L": ["10000","10000","10000","10000","10000","10000","11111"],
    "M": ["10001","11011","10101","10101","10001","10001","10001"],
    "N": ["10001","11001","10101","10011","10001","10001","10001"],
    "O": ["01110","10001","10001","10001","10001","10001","01110"],
    "P": ["11110","10001","10001","11110","10000","10000","10000"],
    "Q": ["01110","10001","10001","10001","10101","10010","01101"],
    "R": ["11110","10001","10001","11110","10100","10010","10001"],
    "S": ["01111","10000","10000","01110","00001","00001","11110"],
    "T": ["11111","00100","00100","00100","00100","00100","00100"],
    "U": ["10001","10001","10001","10001","10001","10001","01110"],
    "V": ["10001","10001","10001","10001","10001","01010","00100"],
    "W": ["10001","10001","10001","10101","10101","11011","10001"],
    "X": ["10001","10001","01010","00100","01010","10001","10001"],
    "Y": ["10001","10001","01010","00100","00100","00100","00100"],
    "Z": ["11111","00001","00010","00100","01000","10000","11111"],
    "0": ["01110","10001","10011","10101","11001","10001","01110"],
    "1": ["00100","01100","00100","00100","00100","00100","01110"],
    "2": ["01110","10001","00001","00010","00100","01000","11111"],
    "3": ["11110","00001","00001","01110","00001","00001","11110"],
    "4": ["00010","00110","01010","10010","11111","00010","00010"],
    "5": ["11111","10000","10000","11110","00001","00001","11110"],
    "6": ["01110","10000","10000","11110","10001","10001","01110"],
    "7": ["11111","00001","00010","00100","01000","01000","01000"],
    "8": ["01110","10001","10001","01110","10001","10001","01110"],
    "9": ["01110","10001","10001","01111","00001","00001","01110"],
    "-": ["00000","00000","00000","11111","00000","00000","00000"],
    ".": ["00000","00000","00000","00000","00000","01100","01100"],
    "'": ["00100","00100","00000","00000","00000","00000","00000"],
    "/": ["00001","00010","00100","01000","10000","00000","00000"],
    "?": ["01110","10001","00001","00010","00100","00000","00100"],
}


# Purpose: Handle append aligned for this operation.
def _append_aligned(blob: bytearray, payload: bytes) -> tuple[int, int]:
    """Handle append aligned for this stage of the Interactive Fiction pipeline."""
    while len(blob) % 4:
        blob.append(0)
    offset = len(blob)
    blob.extend(payload)
    return offset, len(payload)


# Purpose: Build one 5x7 glyph from small XZ-plane quads.
def _glyph_geometry(pattern: list[str]) -> tuple[list[tuple[float, float, float]], list[int]]:
    """Build one 5x7 glyph from small XZ-plane quads."""
    vertices: list[tuple[float, float, float]] = []
    indices: list[int] = []
    cell = 0.16
    pad = 0.018
    for row, bits in enumerate(pattern):
        for col, bit in enumerate(bits):
            if bit != "1":
                continue
            x0 = col * cell + pad
            x1 = (col + 1) * cell - pad
            z0 = row * cell + pad
            z1 = (row + 1) * cell - pad
            base = len(vertices)
            vertices.extend([(x0, 0.0, z0), (x1, 0.0, z0), (x1, 0.0, z1), (x0, 0.0, z1)])
            indices.extend([base, base + 1, base + 2, base, base + 2, base + 3])
    return vertices, indices


# Purpose: Build the one live, self-contained glTF stage map.
def dungeon_map_to_gltf(dungeon: dict[str, Any]) -> dict[str, Any]:
    """Build the one live, self-contained glTF stage map.

    Floors are independently packed in X/Z and stacked on Y.  Room planes use
    the same map-state colors as the SVG.  Typed room objects use role colors
    and role-specific primitive families.  A blue player cylinder is included
    as a dynamic node; browser JS moves it from the same heartbeat as the SVG.
    """
    import math

    blob = bytearray()
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    meshes: list[dict[str, Any]] = []
    materials: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    scene_nodes: list[int] = []

    # Purpose: Handle hex rgba for this operation.
    def hex_rgba(value: str, alpha: float = 1.0) -> list[float]:
        """Handle hex rgba for this stage of the Interactive Fiction pipeline."""
        raw = str(value or "#94a3b8").lstrip("#")
        if len(raw) != 6:
            raw = "94a3b8"
        return [int(raw[i:i+2],16)/255.0 for i in (0,2,4)] + [alpha]

    material_cache: dict[tuple[str,float], int] = {}
    # Purpose: Handle material for this operation.
    def material(color: str, alpha: float = 1.0) -> int:
        """Handle material for this stage of the Interactive Fiction pipeline."""
        key=(str(color),float(alpha))
        if key in material_cache:
            return material_cache[key]
        idx=len(materials)
        materials.append({
            "name":f"mat_{str(color).lstrip('#')}_{idx}",
            "pbrMetallicRoughness":{"baseColorFactor":hex_rgba(color,alpha),"metallicFactor":0.0,"roughnessFactor":0.88},
            "doubleSided":True,
            "alphaMode":"BLEND" if alpha < 0.999 else "OPAQUE",
        })
        material_cache[key]=idx
        return idx

    # Purpose: Add geometry.
    def add_geometry(name: str, vertices: list[tuple[float,float,float]], indices: list[int], mat: int) -> int:
        """Handle add geometry for this stage of the Interactive Fiction pipeline."""
        vbytes=b"".join(struct.pack("<3f",*v) for v in vertices)
        voff,vlen=_append_aligned(blob,vbytes); vview=len(buffer_views)
        buffer_views.append({"buffer":0,"byteOffset":voff,"byteLength":vlen,"target":34962})
        vacc=len(accessors)
        accessors.append({"bufferView":vview,"componentType":5126,"count":len(vertices),"type":"VEC3",
                          "min":[min(v[i] for v in vertices) for i in range(3)],
                          "max":[max(v[i] for v in vertices) for i in range(3)]})
        ibytes=b"".join(struct.pack("<H",i) for i in indices)
        ioff,ilen=_append_aligned(blob,ibytes); iview=len(buffer_views)
        buffer_views.append({"buffer":0,"byteOffset":ioff,"byteLength":ilen,"target":34963})
        iacc=len(accessors)
        accessors.append({"bufferView":iview,"componentType":5123,"count":len(indices),"type":"SCALAR","min":[0],"max":[max(indices)]})
        midx=len(meshes)
        meshes.append({"name":name,"primitives":[{"attributes":{"POSITION":vacc},"indices":iacc,"material":mat}]})
        return midx

    # Purpose: Handle room shape ring for this operation.
    def room_shape_ring(shape: str) -> list[tuple[float, float]]:
        # Every presentation room type gets a stable silhouette in the 3D map.
        # Colors still carry state, while shape remains readable without color.
        """Handle room shape ring for this stage of the Interactive Fiction pipeline."""
        if shape == "square":
            return [(-.5,-.5),(.5,-.5),(.5,.5),(-.5,.5)]
        if shape == "wide_rect":
            return [(-.60,-.42),(.60,-.42),(.60,.42),(-.60,.42)]
        if shape == "diamond":
            return [(0,-.58),(.58,0),(0,.58),(-.58,0)]
        if shape == "trapezoid":
            return [(-.42,-.5),(.42,-.5),(.58,.5),(-.58,.5)]
        sides = {"triangle":3,"pentagon":5,"hexagon":6,"octagon":8,"decagon":10,"dodecagon":12}.get(shape,4)
        rotation = -math.pi/2 if sides % 2 else math.pi/sides
        return [(math.cos(rotation+2.0*math.pi*k/sides)*.5, math.sin(rotation+2.0*math.pi*k/sides)*.5) for k in range(sides)]

    # Purpose: Handle room plate mesh for this operation.
    def room_plate_mesh(color: str, shape: str) -> int:
        """Handle room plate mesh for this stage of the Interactive Fiction pipeline."""
        ring=room_shape_ring(shape)
        vertices=[(0.0,0.0,0.0)]+[(x,0.0,z) for x,z in ring]
        indices=[]
        for k in range(len(ring)):
            indices += [0,1+k,1+((k+1)%len(ring))]
        return add_geometry(f"room_plate_{shape}",vertices,indices,material(color))

    # Purpose: Return walls whose outside edges exactly follow the platform ring.
    def perimeter_wall_geometry(shape: str) -> tuple[list[tuple[float,float,float]], list[int]]:
        """Return walls whose outside edges exactly follow the platform ring."""
        vertices: list[tuple[float,float,float]] = []
        indices: list[int] = []
        ring=room_shape_ring(shape)
        for k,(x0,z0) in enumerate(ring):
            x1,z1=ring[(k+1)%len(ring)]
            base=len(vertices)
            vertices.extend([(x0,0.0,z0),(x1,0.0,z1),(x1,1.0,z1),(x0,1.0,z0)])
            indices.extend([base,base+1,base+2,base,base+2,base+3])
        return vertices,indices

    # Purpose: Handle room platform shape for this operation.
    def room_platform_shape(room: dict[str, Any]) -> str:
        """Handle room platform shape for this stage of the Interactive Fiction pipeline."""
        state=str(room.get("map_state") or "unvisited")
        role=str(room.get("room_role") or "ordinary")
        if state == "portal": return "dodecagon"
        if state == "edge": return "diamond"
        if state == "frontier": return "hexagon"
        if state == "maze": return "triangle"
        if state == "orphaned": return "pentagon"
        if state == "completed": return "octagon"
        if role == "hub": return "decagon"
        if role == "terminal": return "trapezoid"
        if state == "visited": return "wide_rect"
        return "square"

    # Purpose: Handle box geometry for this operation.
    def box_geometry():
        """Handle box geometry for this stage of the Interactive Fiction pipeline."""
        v=[(-.5,-.5,-.5),(.5,-.5,-.5),(.5,.5,-.5),(-.5,.5,-.5),(-.5,-.5,.5),(.5,-.5,.5),(.5,.5,.5),(-.5,.5,.5)]
        i=[0,1,2,0,2,3,4,6,5,4,7,6,0,4,5,0,5,1,3,2,6,3,6,7,1,5,6,1,6,2,0,3,7,0,7,4]
        return v,i
    # Purpose: Handle tetra geometry for this operation.
    def tetra_geometry():
        """Handle tetra geometry for this stage of the Interactive Fiction pipeline."""
        v=[(0,.65,0),(-.58,-.35,-.45),(.58,-.35,-.45),(0,-.35,.62)]
        return v,[0,1,2,0,2,3,0,3,1,1,3,2]
    # Purpose: Handle octa geometry for this operation.
    def octa_geometry():
        """Handle octa geometry for this stage of the Interactive Fiction pipeline."""
        v=[(0,.65,0),(.55,0,0),(0,0,.55),(-.55,0,0),(0,0,-.55),(0,-.65,0)]
        return v,[0,1,2,0,2,3,0,3,4,0,4,1,5,2,1,5,3,2,5,4,3,5,1,4]
    # Purpose: Handle cylinder geometry for this operation.
    def cylinder_geometry(segments=12):
        """Handle cylinder geometry for this stage of the Interactive Fiction pipeline."""
        v=[(0,.5,0),(0,-.5,0)]
        for y in (.5,-.5):
            for k in range(segments):
                a=2*math.pi*k/segments; v.append((math.cos(a)*.5,y,math.sin(a)*.5))
        ind=[]
        top=2; bot=2+segments
        for k in range(segments):
            n=(k+1)%segments
            ind += [0,top+k,top+n,1,bot+n,bot+k,top+k,bot+k,bot+n,top+k,bot+n,top+n]
        return v,ind

    primitive_geometry={"box":box_geometry(),"tetra":tetra_geometry(),"octa":octa_geometry(),"cylinder":cylinder_geometry()}
    role_shape={
        "character":"cylinder","plant":"tetra","liquid":"cylinder","currency":"octa",
        "container":"box","vehicle":"box","portal":"octa","device":"box","food":"tetra",
        "light":"octa","tool":"box","weapon":"tetra","wearable":"cylinder",
        "treasure":"octa","fixture":"box","supporter":"box","object":"box",
    }
    object_mesh_cache: dict[tuple[str,str],int]={}
    # Purpose: Handle object mesh for this operation.
    def object_mesh(role: str, color: str) -> tuple[int,str]:
        """Handle object mesh for this stage of the Interactive Fiction pipeline."""
        shape=role_shape.get(role,"box"); key=(shape,color)
        if key not in object_mesh_cache:
            v,i=primitive_geometry[shape]
            object_mesh_cache[key]=add_geometry(f"object_{role}_{shape}",v,i,material(color))
        return object_mesh_cache[key],shape

    rooms=list(dungeon.get("rooms",[]))
    # Pack each floor independently using rank order from canonical Graphviz X/Z.
    # This keeps topology recognizable while preventing a large 2D graph extent
    # from creating huge empty 3D floors.
    packed: dict[str,tuple[float,float,float]]={}
    room_width=6.0
    portal_room_scale=1.30
    # Portal platforms are physically larger than ordinary rooms.  Floor
    # packing and inter-floor separation therefore use the largest room
    # footprint, not the ordinary-room width, so plates/connectors never crowd
    # adjacent floors and the player cylinder can remain exactly half a floor.
    largest_room_footprint=room_width * (portal_room_scale if any(str(r.get("map_state") or "") == "portal" for r in rooms) else 1.0)
    # Keep stacked GLTF levels deliberately well separated. Player and wall
    # height remain decoupled from floor spacing.
    floor_distance=largest_room_footprint*8.0
    # Use a true square compass grid in the 3D map.  Every cell is deliberately
    # larger than the largest room platform (including Portal rooms), so no
    # room can visually overrun the checker square that owns it.  X and Z use
    # exactly the same spacing, which makes N/S/E/W/diagonal relationships
    # spatially literal instead of stretched by a rectangular cell aspect.
    grid_cell_size=largest_room_footprint*1.50
    grid_cell_width=grid_cell_size
    grid_cell_depth=grid_cell_size
    levels=sorted({int(r.get("layer",0)) for r in rooms})
    all_x=[float((r.get("position") or [0,0,0])[0]) for r in rooms] or [0.0]
    all_z=[float((r.get("position") or [0,0,0])[2]) for r in rooms] or [0.0]
    grid_center_x=(min(all_x)+max(all_x))*.5
    grid_center_z=(min(all_z)+max(all_z))*.5
    for r in rooms:
        pos=r.get("position") or [0,0,0]
        packed[str(r.get("id"))]=((float(pos[0])-grid_center_x)*grid_cell_width, int(r.get("layer",0))*floor_distance, (float(pos[2])-grid_center_z)*grid_cell_depth)

    room_mesh_cache: dict[tuple[str,str],int]={}
    wall_mesh_cache: dict[tuple[str,str],int]={}
    room_node_by_id: dict[str,int]={}
    player_height=largest_room_footprint*.5
    # Lift all room-owned visible geometry slightly above the navigation floor.
    # This leaves a clean visual separation between the checker plane, the
    # connection deck, and the semantic room/object geometry. Runtime links are
    # built from the lifted room bounds and then tucked just beneath the room
    # platform lip, eliminating coplanar z-fighting at connection endpoints.
    room_visual_lift=max(.10, largest_room_footprint*.025)
    # Keep the route deck visibly above room plates and authored terrain. Runtime
    # spatial reconciliation uses this same value when it rebuilds connectors after
    # WorldData room placement, so generated and edited Map geometry agree.
    connector_deck_lift=max(.06, grid_cell_size*.01)
    for room in rooms:
        rid=str(room.get("id")); color=str(room.get("map_color") or ROOM_MAP_COLORS["unvisited"])
        is_portal_room = str(room.get("map_state") or "") == "portal"
        platform_shape = room_platform_shape(room)
        mesh_key=(color,platform_shape)
        if mesh_key not in room_mesh_cache:
            room_mesh_cache[mesh_key]=room_plate_mesh(color,platform_shape)
        if mesh_key not in wall_mesh_cache:
            wall_v,wall_i=perimeter_wall_geometry(platform_shape)
            wall_mesh_cache[mesh_key]=add_geometry(
                f"room_walls_{platform_shape}", wall_v,wall_i,material(color,.18),
            )
        x,y,z=packed.get(rid,(0.0,0.0,0.0))
        visual_y=y+room_visual_lift
        idx=len(nodes); room_node_by_id[rid]=idx
        room_scale = room_width * (portal_room_scale if is_portal_room else 1.0)
        nodes.append({
            "name":f"room:{room.get('name') or rid}","mesh":room_mesh_cache[mesh_key],
            "translation":[x,visual_y,z],"scale":[room_scale,1.0,room_scale],
            "extras":{"type":"room","room_id":rid,"label":room.get("name"),"layer":room.get("layer"),
                      "map_state":room.get("map_state"),"room_role":room.get("room_role"),"platform_shape":platform_shape,
                      "map_color":color,"floor_distance":floor_distance,"platform_top_y":0.0,"player_height":player_height,"visual_lift":room_visual_lift,
                      "grid_cell_width":grid_cell_width,"grid_cell_depth":grid_cell_depth,"grid_cell_size":grid_cell_size,"grid_aspect":"square","grid_ratio":1.0},
        }); scene_nodes.append(idx)
        nodes.append({
            "name":f"walls:{room.get('name') or rid}","mesh":wall_mesh_cache[mesh_key],
            "translation":[x,visual_y,z],"scale":[room_scale,player_height,room_scale],
            "extras":{"type":"room_walls","room_id":rid,"layer":room.get("layer"),"platform_shape":platform_shape,
                      "wall_height":player_height,"platform_top_y":0.0,"perimeter_aligned":True},
        }); scene_nodes.append(len(nodes)-1)
        objects=list(room.get("objects") or [])
        cols=max(1,int(math.ceil(math.sqrt(max(1,len(objects))))))
        for oi,obj in enumerate(objects):
            role=str(obj.get("role") or "object"); color=str(obj.get("color") or "#64748b")
            mesh_idx,shape=object_mesh(role,color)
            row=oi//cols; col=oi%cols
            lx=(col-(cols-1)/2)*.9; lz=(row-(cols-1)/2)*.9
            oid=str(obj.get("id") or obj.get("name") or f"{rid}:{oi}")
            object_scale=.82
            shape_vertices,_=primitive_geometry[shape]
            local_y=-min(v[1] for v in shape_vertices)*object_scale+.03
            nodes.append({
                "name":f"object:{obj.get('name') or oid}","mesh":mesh_idx,
                "translation":[x+lx,visual_y+local_y,z+lz],"scale":[object_scale,object_scale,object_scale],
                "extras":{"type":"object","object_id":oid,"object_name":obj.get("name"),"role":role,
                          "shape":shape,"room_id":rid,"layer":room.get("layer"),"local_x":lx,"local_y":local_y,"local_z":lz,
                          "platform_top_y":0.0},
            }); scene_nodes.append(len(nodes)-1)

    # Connections use thin boxes. Same-floor edges retain their ordinary/Portal
    # styling. Any connection that crosses between floor sections is blue and
    # 25% opaque so the wider vertical topology remains visible without dominating the
    # room platforms.
    box_v,box_i=box_geometry()
    hmesh=add_geometry("connector",box_v,box_i,material("#778396"))
    vmesh=add_geometry("vertical_connector",box_v,box_i,material("#2563eb",.125))
    pmesh_connector=add_geometry("portal_connector",box_v,box_i,material(ROOM_MAP_COLORS["portal"]))
    for conn in dungeon.get("connections",[]):
        a=packed.get(str(conn.get("from"))); b=packed.get(str(conn.get("to")))
        if not a or not b: continue
        ax,ay,az=a; bx,by,bz=b; dx,dy,dz=bx-ax,by-ay,bz-az
        length=(dx*dx+dy*dy+dz*dz)**.5
        if length < .01: continue
        mx,my,mz=(ax+bx)/2,(ay+by)/2,(az+bz)/2
        # Unit box points along local X; quaternion rotates X to edge vector.
        direction=(dx/length,dy/length,dz/length)
        xaxis=(1.0,0.0,0.0); cross=(0.0,-direction[2],direction[1]); dot=direction[0]
        clen=(cross[0]**2+cross[1]**2+cross[2]**2)**.5
        if clen < 1e-8:
            quat=[0.0,0.0,0.0,1.0] if dot>=0 else [0.0,1.0,0.0,0.0]
        else:
            angle=math.acos(max(-1.0,min(1.0,dot))); sh=math.sin(angle/2)/clen
            quat=[cross[0]*sh,cross[1]*sh,cross[2]*sh,math.cos(angle/2)]
        inter_floor = abs(dy) > .01
        # Vertical connectors remain thicker than same-floor links, but the prior
        # 1.44/1.76 widths overwhelmed the expanded floor spacing. Keep them
        # clearly legible without visually turning every vertical edge into a
        # column.
        connector_thickness = (1.90 if conn.get("portal") else 1.65) if inter_floor else (.22 if conn.get("portal") else .14)
        from_layer = int((conn.get("from_position") or [0,0,0])[1])
        to_layer = int((conn.get("to_position") or [0,0,0])[1])
        nodes.append({
            "name":f"connection:{conn.get('from')}->{conn.get('to')}",
            "mesh":vmesh if inter_floor else (pmesh_connector if conn.get("portal") else hmesh),"translation":[mx,my+room_visual_lift+connector_deck_lift,mz],
            "rotation":quat,"scale":[length,connector_thickness,connector_thickness],
            "extras":{"type":"connection","layer":from_layer if from_layer == to_layer else None,
                      "from_layer":from_layer,"to_layer":to_layer,"inter_floor":inter_floor,
                      "connector_deck_lift":connector_deck_lift,**conn},
        }); scene_nodes.append(len(nodes)-1)

    # Dynamic Agatha primitive. Height stays tied to room footprint rather than
    # inter-floor spacing, so expanding the vertical map does not make her taller.
    # The source cylinder is unit height and its bottom lands on the platform.
    pv,pi=cylinder_geometry(16)
    pmesh=add_geometry("player_cylinder",pv,pi,material("#1677ff"))
    nodes.append({
        "name":"Agatha","mesh":pmesh,"translation":[0.0,player_height*.5,0.0],
        "scale":[1.35,player_height,1.35],
        "extras":{"type":"player","floor_distance":floor_distance,"player_height":player_height,
                  "base_mesh_height":1.0,"platform_top_y":0.0},
    }); scene_nodes.append(len(nodes)-1)

    while len(blob)%4: blob.append(0)
    uri="data:application/octet-stream;base64,"+base64.b64encode(bytes(blob)).decode("ascii")
    return {
        "asset":{"version":"2.0","generator":f"CinterForge {PIPELINE_REVISION}"},
        "scene":0,"scenes":[{"name":"CinterForge Stage Map","nodes":scene_nodes}],
        "nodes":nodes,"meshes":meshes,"materials":materials,"accessors":accessors,
        "bufferViews":buffer_views,"buffers":[{"byteLength":len(blob),"uri":uri}],
        "extras":{"schema":"cinterforge.if.current_gltf.v1","story_id":dungeon.get("story_id"),
                  "floor_distance":floor_distance,"room_width":room_width,
                  "layout":"independently packed floors stacked on Y",
                  "spatial_conflicts":dungeon.get("spatial_conflicts",[])},
    }


# Purpose: Write a clean forensic dump of structure mined from the Z-machine payload.
def write_z_structure_output(graph: dict[str, Any], output_dir: Path) -> str:
    """Write a clean forensic dump of structure mined from the Z-machine payload.

    This intentionally excludes traversal states/events and visualization data.
    It preserves the raw Z-machine header, parser vocabulary metadata, static
    object table, object hierarchy, attributes, raw property records and any
    property semantics learned by correlating those raw records with observed
    runtime transitions.
    """
    static_nodes = [
        node for node in graph.get("nodes", [])
        if node.get("type") in {"game", "vocabulary", "object"}
    ]
    static_ids = {str(node.get("id")) for node in static_nodes}
    structural_edge_types = {
        "has_vocabulary", "contains_object_definition", "contains",
        "structural_exit",
    }
    static_edges = [
        edge for edge in graph.get("edges", [])
        if edge.get("type") in structural_edge_types
        and str(edge.get("from")) in static_ids
        and str(edge.get("to")) in static_ids
    ]
    analysis = graph.get("analysis", {})
    payload = {
        "schema": "cinterforge.if.z_structure.v1",
        "pipeline_revision": PIPELINE_REVISION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "story_id": graph.get("story_id"),
        "title": graph.get("title"),
        "runtime": graph.get("runtime"),
        "runtime_sha256": graph.get("runtime_sha256"),
        "zcode_sha256": graph.get("zcode_sha256"),
        "zmachine": graph.get("zmachine", {}),
        "analysis": {
            "static_object_count": analysis.get("static_object_count", 0),
            "static_property_count": analysis.get("static_property_count", 0),
            "dictionary_word_count": analysis.get("dictionary_word_count", 0),
            "inform_parser_metadata": analysis.get("inform_parser_metadata", False),
            "structural_room_count": analysis.get("structural_room_count", 0),
            "structural_exit_count": analysis.get("structural_exit_count", 0),
            "portal_room_reference_count": analysis.get("portal_room_reference_count", 0),
            "possible_key_reference_count": analysis.get("possible_key_reference_count", 0),
            "property_semantics": analysis.get("property_semantics", {}),
        },
        "nodes": static_nodes,
        "edges": static_edges,
    }
    path = output_dir / "z_structure.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    return str(path)



# Purpose: Handle filtered dungeon for this operation.
def _filtered_dungeon(dungeon: dict[str, Any], room_ids: set[str] | None) -> dict[str, Any]:
    """Handle filtered dungeon for this stage of the Interactive Fiction pipeline."""
    if room_ids is None:
        return dungeon
    room_ids={str(v) for v in room_ids}
    out=dict(dungeon)
    out["rooms"]=[dict(r) for r in dungeon.get("rooms",[]) if str(r.get("id")) in room_ids]
    present={str(r.get("id")) for r in out["rooms"]}
    out["connections"]=[dict(c) for c in dungeon.get("connections",[]) if str(c.get("from")) in present and str(c.get("to")) in present]
    out["layers"]=[{"level":l.get("level"),"rooms":[r for r in l.get("rooms",[]) if str(r) in present]} for l in dungeon.get("layers",[]) if any(str(r) in present for r in l.get("rooms",[]))]
    out["view"]="traversal"
    return out


# Purpose: Render a compact, readable floor-by-floor SVG directly from grid coordinates.
def dungeon_map_to_svg(dungeon: dict[str, Any], *, title: str = "Canonical Dungeon Map") -> str:
    """Render a compact, readable floor-by-floor SVG directly from grid coordinates."""
    import html
    rooms=dungeon.get("rooms",[]); conns=dungeon.get("connections",[])
    by_id={str(r.get("id")):r for r in rooms}
    levels=sorted({int(r.get("layer",0)) for r in rooms}, reverse=True) or [0]
    pitch_x,pitch_y=180,104; box_w,box_h=148,58; margin=42; panel_gap=36
    level_bounds={}; cursor_y=52; max_width=900
    for level in levels:
        rs=[r for r in rooms if int(r.get("layer",0))==level]
        xs=[int(r.get("position",[0,0,0])[0]) for r in rs] or [0]; zs=[int(r.get("position",[0,0,0])[2]) for r in rs] or [0]
        minx,maxx,minz,maxz=min(xs),max(xs),min(zs),max(zs)
        width=(maxx-minx+1)*pitch_x+2*margin; height=(maxz-minz+1)*pitch_y+2*margin+38
        level_bounds[level]=(margin,cursor_y,minx,minz,width,height); cursor_y+=height+panel_gap; max_width=max(max_width,width+2*margin)
    total_w=max_width; total_h=cursor_y+margin
    # Purpose: Handle xy for this operation.
    def xy(r):
        """Handle xy for this stage of the Interactive Fiction pipeline."""
        level=int(r.get("layer",0)); ox,oy,minx,minz,_,_=level_bounds[level]; x,_,z=r.get("position",[0,0,0]); return ox+margin+(int(x)-minx)*pitch_x, oy+margin+30+(int(z)-minz)*pitch_y
    vertical_tags={rid:[] for rid in by_id}
    for c in conns:
        a=by_id.get(str(c.get("from"))); b=by_id.get(str(c.get("to")))
        if not a or not b: continue
        if int(a.get("layer",0))!=int(b.get("layer",0)):
            d=str(c.get("direction") or c.get("action") or "vertical")
            vertical_tags[str(a.get("id"))].append(f"{d} -> {b.get('name')}")
    out=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="{total_h}" viewBox="0 0 {total_w} {total_h}">', '<rect width="100%" height="100%" fill="#111318"/>', f'<text x="28" y="32" fill="white" font-family="sans-serif" font-size="22" font-weight="700">{html.escape(title)}</text>']
    for level,(ox,oy,minx,minz,w,h) in level_bounds.items():
        out.append(f'<rect x="{ox}" y="{oy}" width="{w}" height="{h}" rx="16" fill="#181c24" stroke="#596274" stroke-width="2"/>')
        out.append(f'<text x="{ox+16}" y="{oy+27}" fill="#d7dce5" font-family="sans-serif" font-size="17" font-weight="700">Level {level}</text>')
    # Same-floor edges only; vertical destinations are local annotations.
    for c in conns:
        a=by_id.get(str(c.get("from"))); b=by_id.get(str(c.get("to")))
        if not a or not b or int(a.get("layer",0))!=int(b.get("layer",0)): continue
        ax,ay=xy(a); bx,by=xy(b); ax+=box_w/2; ay+=box_h/2; bx+=box_w/2; by+=box_h/2
        dash=' stroke-dasharray="7 5"' if not c.get("spatially_constrained") else ''
        conn_color = ROOM_MAP_COLORS["portal"] if c.get("portal") else "#778396"
        conn_width = "4" if c.get("portal") else "2"
        out.append(f'<path d="M {ax:.1f} {ay:.1f} L {bx:.1f} {by:.1f}" fill="none" stroke="{conn_color}" stroke-width="{conn_width}"{dash}/>')
    for r in rooms:
        x,y=xy(r); cache=r.get("cache_id"); fill="#315a76" if not cache else "#785f25"
        out.append(f'<rect x="{x}" y="{y}" width="{box_w}" height="{box_h}" rx="9" fill="{fill}" stroke="#d5dde8" stroke-width="1.4"/>')
        words=str(r.get("name") or r.get("id")).split(); lines=[]; cur=""
        for w in words:
            if len(cur)+len(w)+1>21 and cur: lines.append(cur); cur=w
            else: cur=(cur+" "+w).strip()
        if cur: lines.append(cur)
        for li,line in enumerate(lines[:2]): out.append(f'<text x="{x+box_w/2}" y="{y+20+li*17}" text-anchor="middle" fill="white" font-family="sans-serif" font-size="12" font-weight="700">{html.escape(line)}</text>')
        tags=[]
        if cache: tags.append(str(cache))
        if r.get("items"): tags.append("items: "+", ".join(str(v) for v in r.get("items",[])[:2]))
        if vertical_tags.get(str(r.get("id"))): tags.append("; ".join(vertical_tags[str(r.get("id"))][:2]))
        if tags: out.append(f'<text x="{x+box_w/2}" y="{y+box_h-5}" text-anchor="middle" fill="#f0cf78" font-family="sans-serif" font-size="8.5">{html.escape(" | ".join(tags)[:95])}</text>')
    out.append('</svg>')
    return "\n".join(out)+"\n"


# Purpose: Generate one glTF directly from canonical IF graph state.
def _write_graph_gltf(graph: dict[str, Any], path: Path) -> Path:
    """Write a glTF directly from canonical graph state, with no DOT/SVG dependency.

    The 3D representation is derived from ``derive_dungeon_map(graph)``.  DOT and
    SVG are presentation siblings, never inputs to this conversion.  Keeping the
    exact-path writer separate lets live presentation and timestamped exports use
    the same authoritative graph -> dungeon -> glTF pipeline.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dungeon_map_to_gltf(derive_dungeon_map(graph))
    _write_text_atomic(path, json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    return path


# Purpose: Atomically publish the one live 3D stage model beside ifplayer.svg.
def _write_current_gltf(graph: dict[str, Any], output_dir: Path) -> Path:
    """Atomically publish the live 3D stage model beside ifplayer.svg."""
    return _write_graph_gltf(graph, _typed_media_path(output_dir / "current_gltf", ".gltf"))


# Purpose: Generate one immutable timestamped Interactive Fiction export bundle.
def _generate_if_export_bundle(
    output_dir: Path,
    graph: dict[str, Any],
    live_payload: dict[str, Any],
    *,
    dark: bool,
) -> dict[str, Any]:
    """Generate Cards plus portable presentation media in one timestamped folder.

    Layout::

        IF Exports/<creation timestamp>/
            Cards/
            Media/
                ifplayer.svg
                current_gltf.gltf
                Thumbnails/

    The GLTF is generated directly from canonical ``graph`` state and therefore
    has no dependency on DOT or SVG.  The SVG is the currently published 2D
    presentation snapshot; thumbnails are copied after card generation has
    synchronized the authoritative thumbnail tree.
    """
    stamp = datetime.now().astimezone().strftime("%Y-%m-%d_%H-%M-%S")
    export_root = output_dir / "IF Exports" / stamp
    suffix = 2
    while export_root.exists():
        export_root = output_dir / "IF Exports" / f"{stamp}_{suffix}"
        suffix += 1

    cards_root = export_root / "Cards"
    media_root = export_root / "Media"
    media_root.mkdir(parents=True, exist_ok=False)

    result = _generate_card_exports(
        output_dir, graph, live_payload, dark=dark, cards_root=cards_root
    )
    exported_gltf = _write_graph_gltf(graph, media_root / "current_gltf.gltf")

    live_svg = _typed_media_path(output_dir / "ifplayer", ".svg")
    if not live_svg.is_file():
        raise FileNotFoundError(f"current IF SVG is missing: {live_svg}")
    exported_svg = media_root / "ifplayer.svg"
    shutil.copy2(live_svg, exported_svg)

    source_thumbnails = output_dir / "Thumbnails"
    exported_thumbnails = media_root / "Thumbnails"
    if not source_thumbnails.is_dir():
        raise FileNotFoundError(f"IF thumbnails are missing: {source_thumbnails}")
    shutil.copytree(source_thumbnails, exported_thumbnails)

    result.update({
        "root": str(export_root),
        "cards_root": str(cards_root),
        "media_root": str(media_root),
        "media": {
            "svg": str(exported_svg),
            "gltf": str(exported_gltf),
            "thumbnails": str(exported_thumbnails),
        },
    })
    return result


# Purpose: Write only SVG presentation output.
def write_dungeon_view_outputs(
    dungeon: dict[str, Any],
    output_base: Path,
    *,
    title: str,
    write_svg: bool = True,
) -> dict[str, str]:
    """Write only SVG presentation output.

    Dungeon data itself already lives in canonical machine-state JSON; duplicating
    it as standalone JSON and GLTF added I/O/conversion cost without helping the
    live traversal viewer.
    """
    if not write_svg:
        return {}
    sp = _typed_media_path(output_base, ".svg")
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(dungeon_map_to_svg(dungeon, title=title), encoding="utf-8")
    return {"svg": str(sp)}

# Purpose: Write dungeon map outputs.
def write_dungeon_map_outputs(graph: dict[str, Any], output_dir: Path) -> dict[str, str]:
    """Write dungeon map outputs to its canonical output location."""
    dungeon = derive_dungeon_map(graph)
    return write_dungeon_view_outputs(dungeon, output_dir / "dungeon_map", title="Canonical Dungeon Map")

# Purpose: Prepare the static/durable IF graph and presentation without running traversal.
def prepare_canonical_if_graph(runtime: Path, output_dir: Path, *, story_id: str, title: str, rebuild_for_runtime: bool = False) -> dict[str, Any]:
    """Prepare the initial canonical graph/presentation without launching Agatha traversal.

    This is the update-data-safe path: preserve any compatible durable graph/checkpoint,
    otherwise mine the Z-machine binary, then publish the default graph, panel, GLTF,
    vocabulary, and HTML artifacts needed by Agatha RAG and the standalone viewer.
    """
    _assert_if_runtime_output_directory(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    _prepare_media_directories(output_dir)

    # Solver semantic language is staged separately from the story parser vocabulary.
    # Human-in-the-Loop additions belong to semantic_language.json; vocabulary.json
    # is regenerated exactly from the Z-machine parser dictionary below.
    semantic_language_path = stage_vocabulary_data(output_dir)
    print(
        f"[interactive_fiction] semantic language staged story={story_id} path={semantic_language_path}",
        flush=True,
    )
    canonical_path = output_dir / "canonical_graph.json"
    session_path = output_dir / "automated_traversal.json"
    fast_resume_path = output_dir / "traversal_resume.json"
    native_resume_backup_path = output_dir / "TraversalState" / "native_resume.json"

    # Runtime launch never resumes or mutates the legacy Python traversal session.
    # Reuse only the durable canonical graph when it matches this story/runtime.
    # Session state is browser-owned and starts independently in Bocfel.
    graph: dict[str, Any] | None = None
    # update-data also preserves a graph that has no traversal checkpoint yet.
    # That is the normal shape of a freshly scraped/static STORY and is already
    # useful to Agatha RAG. Validate its story/runtime identity before reuse.
    if graph is None and canonical_path.exists() and not rebuild_for_runtime:
        try:
            saved_graph = json.loads(canonical_path.read_text(encoding="utf-8"))
            if not isinstance(saved_graph, dict):
                raise RuntimeError("canonical graph JSON is not an object")
            runtime_sha = _sha256_file(runtime)
            graph_story = str(saved_graph.get("story_id") or "")
            graph_runtime = str(saved_graph.get("runtime_sha256") or "").strip()
            if graph_story and graph_story != str(story_id):
                raise RuntimeError(f"graph-story={graph_story!r}")
            if graph_runtime and graph_runtime != runtime_sha:
                raise RuntimeError(
                    f"graph-runtime={graph_runtime[:12]} current-runtime={runtime_sha[:12]}"
                )
            saved_graph["story_id"] = story_id
            saved_graph["runtime_sha256"] = runtime_sha
            graph = saved_graph
            print(
                f"[interactive_fiction] existing static canonical graph reused story={story_id} "
                f"path={canonical_path}",
                flush=True,
            )
        except Exception as exc:
            raise RuntimeError(
                f"Existing canonical graph could not be reused for {story_id}: {exc}. "
                f"Preserving {canonical_path}; delete that graph intentionally to rebuild it."
            ) from exc

    # Persist the direct Z-machine forensic dump immediately, before the
    # potentially long automated traversal starts. For a fresh story folder we
    # mine the binary now; for a resumed folder the saved canonical graph is
    # already the richer source because it includes runtime-learned structure.
    if graph is None:
        graph = static_zmachine_graph(runtime, story_id, title)
    else:
        # A resumed graph may already contain authoritative runtime state/transition
        # evidence even when static compiler-shape inference could not identify
        # rooms on its own (notably original Infocom v3 stories, which do not carry
        # Inform's Class/CompassDirection object conventions).  Correlate those
        # observed room labels and successful moves back onto the compiled object
        # table *before* traversal resumes so pathfinding and specialists receive
        # structural room IDs immediately instead of waiting for traversal to end.
        enrich_zstructure_from_traversal(graph)
        if int((graph.get("analysis") or {}).get("structural_room_count") or 0) > 0 and int(
            (graph.get("analysis") or {}).get("structural_exit_count") or 0
        ) == 0:
            # Older/resumed canonical graphs may contain the complete compiled room
            # catalog but no structural exits because their compiler generation names
            # direction objects differently. Re-run the idempotent static pass after
            # runtime correlation; no traversal reset is required.
            _infer_static_z_semantics(graph)

    # Exact matching authored source is stronger bootstrap evidence than replay
    # visitation or compiler-property heuristics.  Promote every source-authored
    # room first, then merge direct/procedural source topology.  Runtime/replay
    # remains the validator and can add evidence later, but unvisited rooms and
    # duplicate printed names must not disappear from the World Editor.
    runtime_sha = str(graph.get("runtime_sha256") or "").strip() or _sha256_file(runtime)
    source_room_report = promote_matching_source_rooms(
        graph, output_dir, runtime_sha256=runtime_sha,
    )
    source_topology_report = merge_matching_source_topology(
        graph, output_dir, runtime_sha256=runtime_sha,
    )
    analysis = graph.setdefault("analysis", {})
    structural_rooms = [
        node for node in graph.get("nodes", [])
        if isinstance(node, dict) and (
            str(node.get("semantic_role") or "") == "room"
            or bool(node.get("structurally_inferred_room"))
            or str(node.get("type") or "") == "room"
        )
    ]
    analysis["structural_room_count"] = len(structural_rooms)
    analysis["structural_exit_count"] = sum(
        1 for edge in graph.get("edges", [])
        if isinstance(edge, dict) and edge.get("type") == "structural_exit"
    )
    analysis["source_room_promotion_count"] = int(source_room_report.get("promoted_room_count") or 0)
    analysis["source_room_mapped_count"] = int(source_room_report.get("mapped_source_room_count") or 0)
    analysis["source_topology_available"] = bool(source_topology_report.get("available"))
    analysis["source_topology_runtime_match"] = bool(source_topology_report.get("runtime_match"))
    analysis["source_topology_edge_count"] = int(source_topology_report.get("edge_count") or 0)
    analysis["source_topology_merged_edge_count"] = int(source_topology_report.get("merged_edge_count") or 0)
    analysis["source_topology_mapped_room_count"] = int(source_topology_report.get("mapped_source_room_count") or 0)
    print(
        "[interactive_fiction] source topology "
        f"story={story_id} available={bool(source_topology_report.get('available'))} "
        f"runtime_match={bool(source_topology_report.get('runtime_match'))} "
        f"edges={int(source_topology_report.get('edge_count') or 0)} "
        f"merged={int(source_topology_report.get('merged_edge_count') or 0)} "
        f"reason={source_topology_report.get('reason') or source_topology_report.get('source_format') or 'ok'}",
        flush=True,
    )

    # Apply file-backed world metadata before any semantic/presentation staging.
    # Runtime editable JSON wins over checked-in authored JSON; absent files are
    # generated from the current graph/code defaults by --update-data.
    from cinter.ifserver.data.world_data import normalize_with_authored as _world_normalize, apply_to_graph as _world_apply
    _world_apply(graph, _world_normalize(graph, write_canonical=False))

    parser_vocabulary_path = stage_parser_vocabulary(graph, output_dir)
    print(
        f"[interactive_fiction] parser vocabulary staged story={story_id} path={parser_vocabulary_path} "
        f"words={int((graph.get('analysis') or {}).get('dictionary_word_count') or 0)}",
        flush=True,
    )
    analysis = graph.get("analysis", {})
    print(
        f"[interactive_fiction] {story_id}: Z structure "
        f"objects={analysis.get('static_object_count', 0)} "
        f"properties={analysis.get('static_property_count', 0)} "
        f"rooms={analysis.get('structural_room_count', 0)} "
        f"exits={analysis.get('structural_exit_count', 0)} "
        f"portal_keys={analysis.get('possible_key_reference_count', 0)}",
        flush=True,
    )
    environmental_actor_promotions = _promote_environmental_character_actors(graph)
    if environmental_actor_promotions:
        print(
            f"[interactive_fiction] environmental character promotion story={story_id} "
            f"actors={environmental_actor_promotions}",
            flush=True,
        )
    graph["semantic"] = semantic_graph_view(graph)
    _refresh_first_class_locations(graph)
    _refresh_first_class_puzzles(graph)
    graph["graphviz_layout"] = _compute_canonical_graphviz_layout(graph)
    graph["dungeon_map"] = derive_dungeon_map(graph)
    thumbnail_counts = _initialize_card_thumbnails(output_dir, graph)
    print(
        f"[interactive_fiction] card thumbnails ready story={story_id} "
        f"created_agents={thumbnail_counts['agents']} created_rooms={thumbnail_counts['rooms']} "
        f"created_objects={thumbnail_counts['objects']} root={output_dir / 'Thumbnails'}",
        flush=True,
    )
    z_structure_path = write_z_structure_output(graph, output_dir)
    _write_json_atomic(canonical_path, graph)

    # A process restart is a presentation-generation boundary, not a traversal
    # reset.  The durable canonical graph / VM frontier above is preserved, but
    # every fresh invocation republishes the browser-facing artifacts exactly
    # once before traversal resumes.  This guarantees source changes in
    # visualization.py reach the next viewer after Ctrl+C/relaunch without
    # requiring deletion of the story graph/checkpoint.
    initial_canonical_render = render_graphviz(
        _canonical_room_dot(graph), output_dir / "canonical_graph", canonical_layout=True
    )
    canonical_svg_base = _typed_media_path(output_dir / "canonical_graph_base", ".svg")
    canonical_svg_path = Path(initial_canonical_render["svg"])
    canonical_svg_base.parent.mkdir(parents=True, exist_ok=True)
    _copy_file_atomic(canonical_svg_path, canonical_svg_base)
    _write_state_dashboard_svg(
        graph, None, canonical_svg_base, canonical_svg_path, command="", response=""
    )
    startup_svg = _typed_media_path(output_dir / "ifplayer", ".svg")
    _extract_graph_svg_from_dashboard(canonical_svg_path, startup_svg)
    _publish_ifplayer_static_panels(graph, None, output_dir)
    startup_gltf = _write_current_gltf(graph, output_dir)

    # A static/source-authored story is already a complete frozen world even when
    # it has no deterministic Solution replay yet.  Persist the canonical dungeon
    # products here so update-data produces the same runtime contract for those
    # stories as publish_verified_replay_atlas() does for replay-backed stories.
    # IFPlayer consumes these files; it must not depend on a replay existing just
    # to get dungeon_map.json / dungeon_map.gltf.
    dungeon_json = output_dir / "dungeon_map.json"
    _write_json_atomic(dungeon_json, graph["dungeon_map"])
    dungeon_svg = output_dir / "dungeon_map.svg"
    _write_text_atomic(dungeon_svg, dungeon_map_to_svg(graph["dungeon_map"], title=title))
    dungeon_gltf = _write_graph_gltf(graph, output_dir / "dungeon_map.gltf")

    startup_html = _write_ifplayer_html(
        output_dir, story_title=str(graph.get("title") or "Interactive Fiction")
    )
    print(
        f"[interactive_fiction] startup presentation regenerated story={story_id} "
        f"svg={startup_svg} gltf={startup_gltf} html={startup_html} "
        f"entry={output_dir / 'ifplayer.html'} "
        f"resume={'yes' if fast_resume_path.exists() or session_path.exists() else 'no'}",
        flush=True,
    )
    initial_dungeon_outputs: dict[str, str] = {}
    # Canonical artifacts exist before traversal starts.  Do not emit a traversal
    # view here: there is no traversal session yet, and using one before
    # traverse_zmachine() creates it is an ordering error.  traverse_zmachine()
    # owns live progress-frame emission; the final traversal view is written
    # below after the completed session exists.
    print(f"[interactive_fiction] graph artifact: {z_structure_path}", flush=True)
    print(f"[interactive_fiction] graph artifact: {canonical_path}", flush=True)
    print(f"[interactive_fiction] graph artifact: {initial_canonical_render.get('svg')}", flush=True)

    analysis = graph.get("analysis", {}) if isinstance(graph, dict) else {}
    return {
        "schema": "cinterforge.if.graph.prepare.v1",
        "pipeline_revision": PIPELINE_REVISION,
        "z_structure": str(z_structure_path),
        "canonical_graph": str(canonical_path),
        "canonical_render": initial_canonical_render,
        "presentation": str(startup_html),
        "state_count": analysis.get("traversal_state_count", 0),
        "transition_count": analysis.get("traversal_transition_count", 0),
        "truncated": analysis.get("traversal_truncated", False),
        "exploration_status": analysis.get("exploration_status", "not-started"),
        "game_completed": analysis.get("game_completed", False),
        "static_object_count": analysis.get("static_object_count", 0),
        "static_property_count": analysis.get("static_property_count", 0),
        "structural_room_count": analysis.get("structural_room_count", 0),
        "structural_exit_count": analysis.get("structural_exit_count", 0),
        "property_semantics": analysis.get("property_semantics", {}),
    }


# Purpose: Merge a deterministic, solution-verified replay atlas into the canonical graph.
def publish_verified_replay_atlas(
    output_dir: Path,
    replay_steps: list[dict[str, Any]],
    *,
    story_id: str,
    title: str,
    runtime_sha256: str = "",
    random_seed: int | None = None,
) -> dict[str, Any]:
    """Publish deterministic replay evidence and regenerate canonical 2D/3D outputs.

    ``--update-data`` owns this path.  The winning Solution is used only as a
    maintainer oracle: each executed command/result pair is correlated with the
    already-mined structural Z-machine room graph.  Runtime Agatha never reads
    the Solution command program.  It reads only the resulting structural atlas.

    Room resolution deliberately prefers structural identity over printed text:
    unique normalized room names seed identity, then the prior structural room +
    movement command + compiled structural edge carries identity through repeated
    descriptions.  A rejected movement preserves the prior room.
    """
    output_dir = Path(output_dir)
    canonical_path = output_dir / "canonical_graph.json"
    if not canonical_path.is_file():
        raise FileNotFoundError(f"canonical graph missing for verified replay atlas: {canonical_path}")
    graph = json.loads(canonical_path.read_text(encoding="utf-8"))
    if not isinstance(graph, dict):
        raise RuntimeError(f"canonical graph is not an object: {canonical_path}")
    if str(graph.get("story_id") or "") not in {"", str(story_id)}:
        raise RuntimeError(
            f"verified replay story mismatch graph={graph.get('story_id')!r} replay={story_id!r}"
        )
    if runtime_sha256 and str(graph.get("runtime_sha256") or "") not in {"", runtime_sha256}:
        raise RuntimeError("verified replay runtime hash does not match canonical graph runtime")

    def norm(value: Any) -> str:
        return "".join(ch for ch in str(value or "").casefold() if ch.isalnum())

    source_room_promotion_report = promote_matching_source_rooms(
        graph, output_dir,
        runtime_sha256=(runtime_sha256 or str(graph.get("runtime_sha256") or "")),
    )

    # Replay itself can provide the first trustworthy room seed for original
    # Infocom Z3 stories whose compiler conventions expose zero rooms statically.
    # Promote only uniquely named object matches, then recover the large sibling
    # cohort using the same parent + mutual-reference evidence as runtime Z3
    # enrichment.  This is generic structural inference, not title knowledge.
    static_objects = [
        node for node in graph.get("nodes", [])
        if isinstance(node, dict) and str(node.get("type") or "") == "object"
    ]
    object_names: dict[str, list[dict[str, Any]]] = {}
    for node in static_objects:
        key = norm(node.get("name"))
        if key:
            object_names.setdefault(key, []).append(node)
    def replay_printed_room(step: dict[str, Any]) -> str:
        printed = str(step.get("room") or "").strip()
        if printed:
            return printed
        # Bocfel/Glk does not expose the status window used by dumb-Frotz.
        # Recover a room only from an exact complete response line that names a
        # unique structural object; descriptions and substring guesses are not
        # accepted as topology evidence.
        for line in str(step.get("response") or "").replace("\r", "\n").split("\n"):
            candidate = line.strip()
            if candidate and len(object_names.get(norm(candidate), [])) == 1:
                return candidate
        return ""

    replay_seed_parents: set[int] = set()
    for raw_step in replay_steps:
        printed_room = replay_printed_room(raw_step)
        matches = object_names.get(norm(printed_room), []) if printed_room else []
        if len(matches) == 1:
            seed = matches[0]
            seed["semantic_role"] = "room"
            seed["verified_replay_room_seed"] = True
            parent = int(seed.get("parent") or 0)
            if parent > 0:
                replay_seed_parents.add(parent)

    def scalar_object_refs(node: dict[str, Any]) -> set[int]:
        refs: set[int] = set()
        for prop in node.get("properties", []):
            if not isinstance(prop, dict):
                continue
            value = prop.get("value")
            if isinstance(value, int):
                refs.add(value)
            for value in prop.get("words", []) if isinstance(prop.get("words"), list) else []:
                if isinstance(value, int):
                    refs.add(value)
            for interpretation in prop.get("interpretations", []) if isinstance(prop.get("interpretations"), list) else []:
                if isinstance(interpretation, dict) and interpretation.get("kind") == "object_reference":
                    ref = interpretation.get("object_number")
                    if isinstance(ref, int):
                        refs.add(ref)
        return refs

    for parent_number in sorted(replay_seed_parents):
        siblings = [node for node in static_objects if int(node.get("parent") or 0) == parent_number]
        if len(siblings) < 8:
            continue
        sibling_numbers = {int(node.get("object_number") or 0) for node in siblings}
        mutually_linked = [
            node for node in siblings
            if any(ref in sibling_numbers and ref != int(node.get("object_number") or 0) for ref in scalar_object_refs(node))
        ]
        if len(mutually_linked) < max(6, int(len(siblings) * 0.60)):
            continue
        for node in mutually_linked:
            if str(node.get("semantic_role") or "") != "room":
                node["semantic_role"] = "room"
                node["structurally_inferred_room"] = True
                node["room_inference_basis"] = "verified_replay_parent_mutual_reference_cohort"

    room_nodes = {
        str(node.get("id")): node
        for node in graph.get("nodes", [])
        if isinstance(node, dict)
        and (
            str(node.get("semantic_role") or "") == "room"
            or bool(node.get("structurally_inferred_room"))
            or str(node.get("type") or "") == "room"
        )
    }
    names: dict[str, list[str]] = {}
    for rid, node in room_nodes.items():
        key = norm(node.get("name"))
        if key:
            names.setdefault(key, []).append(rid)

    structural_edges: dict[tuple[str, str], list[str]] = {}
    for edge in graph.get("edges", []):
        if not isinstance(edge, dict) or edge.get("type") != "structural_exit":
            continue
        src, dst = str(edge.get("from") or ""), str(edge.get("to") or "")
        direction = _action_direction(str(edge.get("action") or ""))
        if src in room_nodes and dst in room_nodes and direction:
            structural_edges.setdefault((src, direction), []).append(dst)

    observations: list[dict[str, Any]] = []
    replay_edges: list[dict[str, Any]] = []
    previous_room: str | None = None
    resolved_count = 0
    unresolved_count = 0
    for ordinal, raw_step in enumerate(replay_steps, start=1):
        step = dict(raw_step)
        command = str(step.get("command") or "").strip()
        printed_room = replay_printed_room(step)
        direction = _action_direction(command)
        candidates = names.get(norm(printed_room), []) if printed_room else []
        room_id: str | None = None
        basis = ""

        if len(candidates) == 1:
            room_id = candidates[0]
            basis = "unique_structural_room_name"
        elif previous_room and direction:
            edge_targets = structural_edges.get((previous_room, direction), [])
            if len(edge_targets) == 1:
                target = edge_targets[0]
                if not candidates or target in candidates:
                    room_id = target
                    basis = "prior_room_plus_compiled_direction"
        if room_id is None and previous_room and _stationary_inventory_command(command):
            # Inventory transfer semantics preserve the player's structural room.
            # This is exact command evidence and does not depend on printed room
            # text, which is presentation-only and ambiguous in maze/dead-end sets.
            room_id = previous_room
            basis = "stationary_inventory_command_preserves_structural_room"
        if room_id is None and previous_room and printed_room:
            previous_name = str(room_nodes.get(previous_room, {}).get("name") or "")
            if norm(previous_name) == norm(printed_room):
                room_id = previous_room
                basis = "same_printed_room_preserve_structural_identity"
        if room_id is None and previous_room and not printed_room:
            # Other non-direction parser commands can still move through magic
            # words, vehicles, climbing, scripted waits, and puzzle mechanics.
            # Leave them unresolved unless stronger structural evidence exists.
            pass

        if room_id:
            resolved_count += 1
            node = room_nodes.get(room_id)
            if node is not None:
                node["verified_replay_observed"] = True
                node["verified_replay_first_ordinal"] = min(
                    int(node.get("verified_replay_first_ordinal") or ordinal), ordinal
                )
                node["state_count"] = max(1, int(node.get("state_count") or 0))
        else:
            unresolved_count += 1

        observation = {
            "ordinal": ordinal,
            "kind": str(step.get("kind") or "baseline"),
            "baseline_index": step.get("baseline_index"),
            "command": command,
            "printed_room": printed_room or None,
            "structural_room_id": room_id,
            "identity_basis": basis or "unresolved",
            "score": step.get("score"),
            "moves": step.get("moves"),
            "response_sha256": hashlib.sha256(str(step.get("response") or "").encode("utf-8")).hexdigest(),
        }
        observations.append(observation)

        if previous_room and room_id and previous_room != room_id:
            replay_edge = {
                "from": previous_room,
                "to": room_id,
                "action": command,
                "direction": direction,
                "ordinal": ordinal,
                "basis": "verified_solution_replay",
            }
            replay_edges.append(replay_edge)
            exists = any(
                isinstance(edge, dict)
                and edge.get("type") == "structural_exit"
                and str(edge.get("from") or "") == previous_room
                and str(edge.get("to") or "") == room_id
                and _action_direction(str(edge.get("action") or "")) == direction
                for edge in graph.get("edges", [])
            )
            if direction and not exists:
                graph.setdefault("edges", []).append({
                    "type": "structural_exit",
                    "from": previous_room,
                    "to": room_id,
                    "action": direction,
                    "basis": "verified_solution_replay",
                    "speculative": False,
                    "verified_replay": True,
                })
            elif not direction:
                # A successful replay can move between structural rooms without
                # a compass command: magic words, vehicles, scripted waits,
                # climbing fixtures, puzzle actions, teleports, and similar
                # mechanics all do this.  These transitions are indispensable
                # topology evidence, but the winning replay command itself must
                # never become runtime solver knowledge.  Publish a non-routable
                # structural bridge with an opaque action instead.  Presentation
                # uses it to connect the world; solver pathfinding continues to
                # require an independently learned mechanic/action.
                bridge_exists = any(
                    isinstance(edge, dict)
                    and edge.get("type") == "structural_procedural_bridge"
                    and str(edge.get("from") or "") == previous_room
                    and str(edge.get("to") or "") == room_id
                    for edge in graph.get("edges", [])
                )
                if not bridge_exists:
                    graph.setdefault("edges", []).append({
                        "type": "structural_procedural_bridge",
                        "from": previous_room,
                        "to": room_id,
                        "action": "procedural",
                        "basis": "verified_solution_replay_procedural_bridge",
                        "speculative": False,
                        "verified_replay": True,
                        "solver_traversable": False,
                        "replay_ordinal": ordinal,
                    })
        if room_id:
            previous_room = room_id

    # Learn compiler direction-property semantics from replay-proven room moves,
    # then expand those semantics across the whole recovered structural room
    # cohort.  This is the build-time counterpart of runtime correlation: the
    # winning replay supplies trustworthy transition evidence and the Z-machine
    # object table supplies global topology.  A property number is accepted only
    # when every replay observation for that property agrees on one direction.
    property_direction_evidence: dict[tuple[int, str], int] = {}
    property_direction_conflicts: dict[int, set[str]] = {}
    room_numbers = {
        int(node.get("object_number") or 0): rid
        for rid, node in room_nodes.items()
        if int(node.get("object_number") or 0) > 0
    }
    for edge in replay_edges:
        direction = str(edge.get("direction") or "").strip()
        src = room_nodes.get(str(edge.get("from") or ""))
        dst = room_nodes.get(str(edge.get("to") or ""))
        if not direction or not src or not dst:
            continue
        dst_number = int(dst.get("object_number") or 0)
        for prop in src.get("properties", []):
            if not isinstance(prop, dict) or dst_number not in scalar_object_refs({"properties": [prop]}):
                continue
            pnum = int(prop.get("number") or 0)
            if pnum <= 0:
                continue
            property_direction_evidence[(pnum, direction)] = property_direction_evidence.get((pnum, direction), 0) + 1
            property_direction_conflicts.setdefault(pnum, set()).add(direction)

    learned_property_directions: dict[int, str] = {}
    for (pnum, direction), count in sorted(
        property_direction_evidence.items(), key=lambda item: (-item[1], item[0])
    ):
        if pnum in learned_property_directions:
            continue
        if len(property_direction_conflicts.get(pnum, set())) == 1:
            learned_property_directions[pnum] = direction

    # Static Z-machine analysis may already have proven some compiler property
    # meanings before replay.  Replay remains the higher-confidence authority,
    # but those non-conflicting static meanings are valid seeds for the closure
    # pass below.  This is particularly important for original Infocom Z3 games
    # where the room cohort is recovered only after the first replay observation.
    for raw_pnum, raw_direction in dict((graph.get("analysis") or {}).get("static_direction_properties") or {}).items():
        try:
            pnum = int(raw_pnum)
        except (TypeError, ValueError):
            continue
        direction = _action_direction(str(raw_direction or ""))
        if pnum > 0 and direction and pnum not in property_direction_conflicts:
            learned_property_directions.setdefault(pnum, direction)

    # Direction-property meanings occur globally in a compiled story.  Once one
    # property is known, every direct room reference using it is a proven
    # directional adjacency.  A reciprocal adjacency can then prove the inverse
    # property on the destination room.  Iterate this implication to a fixed
    # point.  This closes the large disconnected room clouds that result when a
    # winning walkthrough traverses only a subset of the map.
    inverse_direction = {
        "north": "south", "south": "north",
        "east": "west", "west": "east",
        "northeast": "southwest", "southwest": "northeast",
        "northwest": "southeast", "southeast": "northwest",
        "up": "down", "down": "up",
        "in": "out", "out": "in",
    }

    def _room_ref_properties(node: dict[str, Any], target_number: int) -> list[int]:
        out: list[int] = []
        for prop in node.get("properties", []):
            if not isinstance(prop, dict):
                continue
            pnum = int(prop.get("number") or 0)
            if pnum > 0 and target_number in scalar_object_refs({"properties": [prop]}):
                out.append(pnum)
        return sorted(set(out))

    reciprocal_inferred = 0
    changed = True
    while changed:
        changed = False
        for src_id, src in room_nodes.items():
            src_number = int(src.get("object_number") or 0)
            if src_number <= 0:
                continue
            for prop in src.get("properties", []):
                if not isinstance(prop, dict):
                    continue
                pnum = int(prop.get("number") or 0)
                direction = learned_property_directions.get(pnum)
                reverse = inverse_direction.get(direction or "")
                if not direction or not reverse:
                    continue
                for target_number in scalar_object_refs({"properties": [prop]}):
                    dst_id = room_numbers.get(int(target_number))
                    dst = room_nodes.get(dst_id or "")
                    if not dst or dst_id == src_id:
                        continue
                    reverse_props = _room_ref_properties(dst, src_number)
                    # Only a unique reciprocal room-reference property is safe
                    # to interpret.  Never guess when multiple properties point
                    # back to the same room.
                    if len(reverse_props) != 1:
                        continue
                    rpnum = reverse_props[0]
                    existing = learned_property_directions.get(rpnum)
                    if existing and existing != reverse:
                        continue
                    if not existing:
                        learned_property_directions[rpnum] = reverse
                        reciprocal_inferred += 1
                        changed = True

    existing_exit_keys = {
        (str(edge.get("from") or ""), str(edge.get("to") or ""), str(edge.get("action") or "").casefold().strip())
        for edge in graph.get("edges", [])
        if isinstance(edge, dict) and edge.get("type") == "structural_exit"
    }
    expanded_exit_count = 0
    for src_id, node in room_nodes.items():
        for prop in node.get("properties", []):
            if not isinstance(prop, dict):
                continue
            pnum = int(prop.get("number") or 0)
            direction = learned_property_directions.get(pnum)
            if not direction:
                continue
            for target_number in scalar_object_refs({"properties": [prop]}):
                dst_id = room_numbers.get(int(target_number))
                if not dst_id or dst_id == src_id:
                    continue
                key = (src_id, dst_id, direction)
                if key in existing_exit_keys:
                    continue
                graph.setdefault("edges", []).append({
                    "type": "structural_exit",
                    "from": src_id,
                    "to": dst_id,
                    "action": direction,
                    "property_number": pnum,
                    "basis": "verified_solution_replay_property_correlation",
                    "speculative": False,
                    "verified_replay_inferred": True,
                })
                existing_exit_keys.add(key)
                expanded_exit_count += 1

    # Exact-runtime-matching authored source closes topology that binary property
    # inference cannot represent reliably (duplicate room names, conditional exits,
    # procedural geography).  The merge itself is hash-gated and de-duplicates
    # existing edges, so it is safe to run even when the inferred graph is already
    # connected.  Direct authored exits also override conflicting property-derived
    # directional guesses.
    source_topology_report = merge_matching_source_topology(
        graph, output_dir, runtime_sha256=(runtime_sha256 or str(graph.get("runtime_sha256") or "")),
    )
    print(
        "[interactive_fiction] source topology "
        f"story={story_id} available={bool(source_topology_report.get('available'))} "
        f"runtime_match={bool(source_topology_report.get('runtime_match'))} "
        f"edges={int(source_topology_report.get('edge_count') or 0)} "
        f"merged={int(source_topology_report.get('merged_edge_count') or 0)} "
        f"reason={source_topology_report.get('reason') or source_topology_report.get('source_format') or 'ok'}",
        flush=True,
    )

    # Report final structural connectivity after directional closure and
    # procedural bridge promotion.  A component here is a real unexplained
    # topology island, not merely a layout artifact.
    topology_edge_types = {"structural_exit", "structural_procedural_bridge"}
    # Re-run unresolved replay identity after structural topology enrichment.
    # Duplicate-description rooms such as classic mazes cannot be identified by
    # their printed title.  Once compiler direction properties have expanded the
    # canonical structural exits, previous exact room ID + movement command can
    # resolve them deterministically.  This is structural proof only; text is not
    # used to choose among rooms.
    final_structural_edges: dict[tuple[str, str], set[str]] = {}
    for edge in graph.get("edges", []):
        if not isinstance(edge, dict) or edge.get("type") != "structural_exit":
            continue
        src = str(edge.get("from") or "")
        dst = str(edge.get("to") or "")
        direction = _action_direction(str(edge.get("action") or ""))
        if src in room_nodes and dst in room_nodes and direction:
            final_structural_edges.setdefault((src, direction), set()).add(dst)

    previous_room = None
    for observation in observations:
        room_id = str(observation.get("structural_room_id") or "").strip()
        if not room_id and previous_room:
            command = str(observation.get("command") or "")
            direction = _action_direction(command)
            targets = final_structural_edges.get((previous_room, direction), set()) if direction else set()
            if len(targets) == 1:
                room_id = next(iter(targets))
                observation["structural_room_id"] = room_id
                observation["identity_basis"] = "prior_room_plus_enriched_structural_direction"
            elif _stationary_inventory_command(command):
                room_id = previous_room
                observation["structural_room_id"] = room_id
                observation["identity_basis"] = "stationary_inventory_command_preserves_structural_room"
        if room_id:
            previous_room = room_id

    resolved_count = sum(1 for observation in observations if str(observation.get("structural_room_id") or "").strip())
    unresolved_count = len(observations) - resolved_count

    # Build promotion must never lose a transition that the successful replay
    # actually traversed.  Source/static topology can add more structure, but it
    # cannot replace or erase replay-proven adjacency.  Verify the final canonical
    # graph before rendering/promotion so missing Graph connections fail at Build,
    # not later as a partially disconnected editor view.
    final_topology_pairs = {
        (str(edge.get("from") or ""), str(edge.get("to") or ""))
        for edge in graph.get("edges", [])
        if isinstance(edge, dict)
        and str(edge.get("type") or "") in topology_edge_types
    }
    missing_replay_pairs = sorted({
        (str(edge.get("from") or ""), str(edge.get("to") or ""))
        for edge in replay_edges
        if (str(edge.get("from") or ""), str(edge.get("to") or "")) not in final_topology_pairs
    })
    if missing_replay_pairs:
        raise RuntimeError(
            f"{story_id}: verified replay transitions were lost during topology reconciliation: {missing_replay_pairs}"
        )

    topology_adjacency: dict[str, set[str]] = {rid: set() for rid in room_nodes}
    procedural_bridge_count = 0
    for edge in graph.get("edges", []):
        if not isinstance(edge, dict) or str(edge.get("type") or "") not in topology_edge_types:
            continue
        src = str(edge.get("from") or "")
        dst = str(edge.get("to") or "")
        if src not in room_nodes or dst not in room_nodes or src == dst:
            continue
        topology_adjacency[src].add(dst)
        topology_adjacency[dst].add(src)
        if edge.get("type") == "structural_procedural_bridge":
            procedural_bridge_count += 1
    topology_components: list[list[str]] = []
    unseen_rooms = set(room_nodes)
    while unseen_rooms:
        seed = min(unseen_rooms)
        unseen_rooms.remove(seed)
        pending = [seed]
        component: list[str] = []
        while pending:
            current = pending.pop()
            component.append(current)
            for neighbor in sorted(topology_adjacency.get(current, set())):
                if neighbor in unseen_rooms:
                    unseen_rooms.remove(neighbor)
                    pending.append(neighbor)
        topology_components.append(sorted(component))
    topology_components.sort(key=lambda component: (-len(component), component))

    atlas = {
        "schema": "cinterforge.if.deterministic-traversal-atlas.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "story_id": story_id,
        "title": title,
        "runtime_sha256": runtime_sha256 or str(graph.get("runtime_sha256") or ""),
        "random_seed": random_seed,
        "structural_room_count": len(room_nodes),
        "resolved_replay_observations": resolved_count,
        "unresolved_replay_observations": unresolved_count,
        "verified_replay_transition_count": len(replay_edges),
        "learned_direction_properties": {str(k): v for k, v in sorted(learned_property_directions.items())},
        "expanded_structural_exit_count": expanded_exit_count,
        "reciprocal_direction_property_count": reciprocal_inferred,
        "procedural_bridge_count": procedural_bridge_count,
        "source_room_promotion": source_room_promotion_report,
        "source_topology": {k: v for k, v in source_topology_report.items() if k != "edges"},
        "connected_component_count": len(topology_components),
        "connected_component_sizes": [len(component) for component in topology_components],
        "rooms": [
            {
                "id": rid,
                "name": str(node.get("name") or rid),
                "verified_replay_observed": bool(node.get("verified_replay_observed")),
                "first_replay_ordinal": node.get("verified_replay_first_ordinal"),
            }
            for rid, node in sorted(room_nodes.items())
        ],
        "observations": observations,
        "verified_transitions": replay_edges,
    }
    atlas_path = output_dir / "deterministic_atlas.json"
    _write_json_atomic(atlas_path, atlas)

    analysis = graph.setdefault("analysis", {})
    analysis["structural_room_count"] = len(room_nodes)
    analysis["structural_exit_count"] = sum(
        1 for edge in graph.get("edges", [])
        if isinstance(edge, dict) and edge.get("type") == "structural_exit"
    )
    analysis["deterministic_atlas_schema"] = atlas["schema"]
    analysis["deterministic_atlas_relative_path"] = atlas_path.name
    analysis["verified_replay_observation_count"] = resolved_count
    analysis["verified_replay_unresolved_count"] = unresolved_count
    analysis["verified_replay_transition_count"] = len(replay_edges)
    analysis["verified_replay_learned_direction_properties"] = {
        str(k): v for k, v in sorted(learned_property_directions.items())
    }
    analysis["verified_replay_expanded_structural_exits"] = expanded_exit_count
    analysis["verified_replay_reciprocal_direction_properties"] = reciprocal_inferred
    analysis["verified_replay_procedural_bridge_count"] = procedural_bridge_count
    analysis["source_room_promotion_count"] = int(source_room_promotion_report.get("promoted_room_count") or 0)
    analysis["source_room_mapped_count"] = int(source_room_promotion_report.get("mapped_source_room_count") or 0)
    analysis["source_topology_available"] = bool(source_topology_report.get("available"))
    analysis["source_topology_runtime_match"] = bool(source_topology_report.get("runtime_match"))
    analysis["source_topology_edge_count"] = int(source_topology_report.get("edge_count") or 0)
    analysis["source_topology_merged_edge_count"] = int(source_topology_report.get("merged_edge_count") or 0)
    analysis["source_topology_mapped_room_count"] = int(source_topology_report.get("mapped_source_room_count") or 0)
    analysis["structural_connected_component_count"] = len(topology_components)
    analysis["structural_connected_component_sizes"] = [len(component) for component in topology_components]
    analysis["structural_exit_count"] = sum(
        1 for edge in graph.get("edges", [])
        if isinstance(edge, dict) and edge.get("type") == "structural_exit"
    )
    analysis["deterministic_map_available"] = True
    graph["semantic"] = semantic_graph_view(graph)
    _refresh_first_class_locations(graph)
    _refresh_first_class_puzzles(graph)
    graph["graphviz_layout"] = _compute_canonical_graphviz_layout(graph)
    graph["dungeon_map"] = derive_dungeon_map(graph)
    _write_json_atomic(canonical_path, graph)

    canonical_render = render_graphviz(
        _canonical_room_dot(graph), output_dir / "canonical_graph", canonical_layout=True
    )
    canonical_svg = Path(canonical_render["svg"])
    canonical_svg_base = _typed_media_path(output_dir / "canonical_graph_base", ".svg")
    _copy_file_atomic(canonical_svg, canonical_svg_base)
    _write_state_dashboard_svg(graph, None, canonical_svg_base, canonical_svg, command="", response="")
    current_svg = _typed_media_path(output_dir / "ifplayer", ".svg")
    _extract_graph_svg_from_dashboard(canonical_svg, current_svg)
    current_gltf = _write_current_gltf(graph, output_dir)
    dungeon_json = output_dir / "dungeon_map.json"
    _write_json_atomic(dungeon_json, graph["dungeon_map"])
    dungeon_svg = output_dir / "dungeon_map.svg"
    _write_text_atomic(dungeon_svg, dungeon_map_to_svg(graph["dungeon_map"], title=title))
    dungeon_gltf = _write_graph_gltf(graph, output_dir / "dungeon_map.gltf")

    return {
        "atlas": str(atlas_path),
        "canonical_graph": str(canonical_path),
        "canonical_svg": str(canonical_svg),
        "current_svg": str(current_svg),
        "current_gltf": str(current_gltf),
        "dungeon_json": str(dungeon_json),
        "dungeon_svg": str(dungeon_svg),
        "dungeon_gltf": str(dungeon_gltf),
        "resolved_observations": resolved_count,
        "unresolved_observations": unresolved_count,
        "verified_transitions": len(replay_edges),
        "learned_direction_properties": len(learned_property_directions),
        "expanded_structural_exits": expanded_exit_count,
        "reciprocal_direction_properties": reciprocal_inferred,
        "procedural_bridges": procedural_bridge_count,
        "connected_components": len(topology_components),
        "connected_component_sizes": [len(component) for component in topology_components],
    }


# Purpose: Build canonical IF graph.
def build_canonical_if_graph(runtime: Path, output_dir: Path, *, story_id: str, title: str, render_frames: bool = True) -> dict[str, Any]:
    """Build canonical if graph from the supplied canonical inputs."""
    _assert_if_runtime_output_directory(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    _prepare_media_directories(output_dir)

    # Solver semantic language is staged separately from the story parser vocabulary.
    # Human-in-the-Loop additions belong to semantic_language.json; vocabulary.json
    # is regenerated exactly from the Z-machine parser dictionary below.
    semantic_language_path = stage_vocabulary_data(output_dir)
    print(
        f"[interactive_fiction] semantic language staged story={story_id} path={semantic_language_path}",
        flush=True,
    )
    canonical_path = output_dir / "canonical_graph.json"
    session_path = output_dir / "automated_traversal.json"
    fast_resume_path = output_dir / "traversal_resume.json"
    native_resume_backup_path = output_dir / "TraversalState" / "native_resume.json"

    # If this story folder already contains a compatible traversal checkpoint,
    # keep the learned canonical graph and continue from its persistent VM
    # frontier. Deleting the story graph folder is the explicit clean-start
    # operation. If the runtime changed, discard the checkpoint automatically.
    graph: dict[str, Any] | None = None
    if canonical_path.exists() and (fast_resume_path.exists() or native_resume_backup_path.exists() or session_path.exists()):
        try:
            saved_graph = json.loads(canonical_path.read_text(encoding="utf-8"))
            saved_session_path = (
                fast_resume_path if fast_resume_path.exists()
                else native_resume_backup_path if native_resume_backup_path.exists()
                else session_path
            )
            saved_session = json.loads(saved_session_path.read_text(encoding="utf-8"))
            runtime_sha = _sha256_file(runtime)
            compatible = False
            adopted_session_runtime = False
            reasons: list[str] = []
            if not isinstance(saved_graph, dict) or not isinstance(saved_session, dict):
                reasons.append("invalid-json-shape")
            else:
                graph_story = str(saved_graph.get("story_id") or "")
                session_story = str(saved_session.get("story_id") or "")
                graph_runtime = str(saved_graph.get("runtime_sha256") or "").strip()
                session_runtime = str(saved_session.get("runtime_sha256") or "").strip()

                if graph_story != str(story_id):
                    reasons.append(f"graph-story={saved_graph.get('story_id')!r}")
                if session_story and session_story != str(story_id):
                    reasons.append(f"session-story={saved_session.get('story_id')!r}")
                if graph_runtime and graph_runtime != runtime_sha:
                    reasons.append(
                        f"graph-runtime={graph_runtime[:12]} current-runtime={runtime_sha[:12]}"
                    )
                if session_runtime and session_runtime != runtime_sha:
                    reasons.append(
                        f"session-runtime={session_runtime[:12]} current-runtime={runtime_sha[:12]}"
                    )
                if not graph_runtime and not session_runtime:
                    reasons.append("checkpoint-has-no-runtime-sha256")

                compatible = not reasons
                if compatible:
                    # Older/native checkpoints can have a valid canonical runtime
                    # hash but omit the duplicate session-level hash.  The outer
                    # update-data runtime pinning deliberately accepts that shape;
                    # the graph builder must make the same compatibility decision.
                    # Adopt the missing metadata in place instead of throwing away
                    # a perfectly restorable VM frontier.
                    if not graph_runtime:
                        saved_graph["runtime_sha256"] = runtime_sha
                    if not session_runtime:
                        saved_session["runtime_sha256"] = runtime_sha
                        adopted_session_runtime = True
                    if not session_story:
                        saved_session["story_id"] = story_id

            if compatible:
                graph = saved_graph
                if adopted_session_runtime:
                    _write_json_atomic(saved_session_path, saved_session)
                    print(
                        f"[interactive_fiction] existing traversal checkpoint upgraded story={story_id} "
                        f"adopted session runtime hash={runtime_sha[:12]}",
                        flush=True,
                    )
                derived_counter_repair = _repair_native_resume_derived_counter_drift(saved_session)
                if derived_counter_repair is not None:
                    _write_json_atomic(saved_session_path, saved_session)
                    print(
                        f"[interactive_fiction] repaired native resume derived counters story={story_id} "
                        f"old={derived_counter_repair['old']} new={derived_counter_repair['new']} "
                        f"reason=authoritative-attempt-ledger-rebase",
                        flush=True,
                    )
                resume_kind = _checkpoint_resume_kind(saved_session)
                print(
                    f"[interactive_fiction] existing traversal checkpoint found story={story_id} "
                    f"kind={resume_kind}; resuming from {output_dir}",
                    flush=True,
                )
            else:
                # The graph folder is the explicit traversal lifetime boundary.
                # Never silently overwrite an incompatible checkpoint: that can
                # destroy tens of thousands of attempted actions and its VM save
                # frontier.  A clean start requires the maintainer to delete this
                # story graph folder explicitly.
                raise RuntimeError(
                    f"existing traversal checkpoint incompatible story={story_id} "
                    f"reasons={reasons or ['unknown']}; preserving checkpoint. "
                    f"Delete {output_dir} to start over intentionally."
                )
        except RuntimeError:
            # Compatibility failures are intentionally fatal. Never fall through
            # to a fresh static graph because doing so overwrites the durable
            # canonical/session JSON and can then cause traversal saves to be
            # deleted as "stale". The graph folder is the explicit reset boundary.
            raise
        except Exception as exc:
            raise RuntimeError(
                f"Existing traversal checkpoint could not be loaded for {story_id}: {exc}. "
                f"Checkpoint preserved at {output_dir}; delete that story graph folder explicitly to start over."
            ) from exc

    # Persist the direct Z-machine forensic dump immediately, before the
    # potentially long automated traversal starts. For a fresh story folder we
    # mine the binary now; for a resumed folder the saved canonical graph is
    # already the richer source because it includes runtime-learned structure.
    if graph is None:
        graph = static_zmachine_graph(runtime, story_id, title)
    else:
        # A resumed graph can contain authoritative runtime states/transitions
        # that identify rooms which the compiler-only pass could not classify.
        # This is especially important for classic v3 stories without Inform's
        # Room/CompassDirection class conventions.  Promote that persisted
        # evidence before semantic views, pathfinding, specialists, or the first
        # presentation frame are constructed.
        enrich_zstructure_from_traversal(graph)
        if int((graph.get("analysis") or {}).get("structural_room_count") or 0) > 0:
            # Re-run the idempotent static pass after runtime promotion so any
            # newly known rooms can contribute property/portal semantics.
            _infer_static_z_semantics(graph)
    # Build and launch must consume the same exact-runtime source authority.
    # The preparation path already performs this merge; the full graph builder
    # historically skipped it, which allowed a 30-room/0-exit graph to be
    # regenerated and promoted even though Project Source contained the exits.
    runtime_sha = str(graph.get("runtime_sha256") or "").strip() or _sha256_file(runtime)
    source_room_report = promote_matching_source_rooms(
        graph, output_dir, runtime_sha256=runtime_sha,
    )
    source_topology_report = merge_matching_source_topology(
        graph, output_dir, runtime_sha256=runtime_sha,
    )
    analysis = graph.setdefault("analysis", {})
    structural_rooms = [
        node for node in graph.get("nodes", [])
        if isinstance(node, dict) and (
            str(node.get("semantic_role") or "") == "room"
            or bool(node.get("structurally_inferred_room"))
            or str(node.get("type") or "") == "room"
        )
    ]
    analysis["structural_room_count"] = len(structural_rooms)
    analysis["structural_exit_count"] = sum(
        1 for edge in graph.get("edges", [])
        if isinstance(edge, dict) and edge.get("type") == "structural_exit"
    )
    analysis["source_room_promotion_count"] = int(source_room_report.get("promoted_room_count") or 0)
    analysis["source_room_mapped_count"] = int(source_room_report.get("mapped_source_room_count") or 0)
    analysis["source_topology_available"] = bool(source_topology_report.get("available"))
    analysis["source_topology_runtime_match"] = bool(source_topology_report.get("runtime_match"))
    analysis["source_topology_edge_count"] = int(source_topology_report.get("edge_count") or 0)
    analysis["source_topology_merged_edge_count"] = int(source_topology_report.get("merged_edge_count") or 0)
    analysis["source_topology_mapped_room_count"] = int(source_topology_report.get("mapped_source_room_count") or 0)
    print(
        "[interactive_fiction] source topology "
        f"story={story_id} available={bool(source_topology_report.get('available'))} "
        f"runtime_match={bool(source_topology_report.get('runtime_match'))} "
        f"edges={int(source_topology_report.get('edge_count') or 0)} "
        f"merged={int(source_topology_report.get('merged_edge_count') or 0)} "
        f"reason={source_topology_report.get('reason') or source_topology_report.get('source_format') or 'ok'}",
        flush=True,
    )

    parser_vocabulary_path = stage_parser_vocabulary(graph, output_dir)
    print(
        f"[interactive_fiction] parser vocabulary staged story={story_id} path={parser_vocabulary_path} "
        f"words={int((graph.get('analysis') or {}).get('dictionary_word_count') or 0)}",
        flush=True,
    )
    analysis = graph.get("analysis", {})
    print(
        f"[interactive_fiction] {story_id}: Z structure "
        f"objects={analysis.get('static_object_count', 0)} "
        f"properties={analysis.get('static_property_count', 0)} "
        f"rooms={analysis.get('structural_room_count', 0)} "
        f"exits={analysis.get('structural_exit_count', 0)} "
        f"portal_keys={analysis.get('possible_key_reference_count', 0)}",
        flush=True,
    )
    environmental_actor_promotions = _promote_environmental_character_actors(graph)
    if environmental_actor_promotions:
        print(
            f"[interactive_fiction] environmental character promotion story={story_id} "
            f"actors={environmental_actor_promotions}",
            flush=True,
        )
    graph["semantic"] = semantic_graph_view(graph)
    _refresh_first_class_locations(graph)
    _refresh_first_class_puzzles(graph)

    # Runtime launches normally begin from the canonical graph produced by
    # --update-data, including its Graphviz coordinates.  Reuse that frozen
    # layout when present; computing it again would make the shipped player
    # depend on an external `dot` executable for no benefit.  If the layout is
    # genuinely absent, generate it now.  That keeps source/standalone bootstrap
    # behavior intact while making packaged launches dependency-light.
    existing_graphviz_layout = graph.get("graphviz_layout")
    if not isinstance(existing_graphviz_layout, dict) or not (existing_graphviz_layout.get("positions") or {}):
        graph["graphviz_layout"] = _compute_canonical_graphviz_layout(graph)
    else:
        print(
            f"[interactive_fiction] reused canonical Graphviz layout story={story_id} "
            f"positions={len(existing_graphviz_layout.get('positions') or {})}",
            flush=True,
        )
    graph["dungeon_map"] = derive_dungeon_map(graph)
    thumbnail_counts = _initialize_card_thumbnails(output_dir, graph)
    print(
        f"[interactive_fiction] card thumbnails ready story={story_id} "
        f"created_agents={thumbnail_counts['agents']} created_rooms={thumbnail_counts['rooms']} "
        f"created_objects={thumbnail_counts['objects']} root={output_dir / 'Thumbnails'}",
        flush=True,
    )
    z_structure_path = write_z_structure_output(graph, output_dir)
    _write_json_atomic(canonical_path, graph)

    # A process restart is a presentation-generation boundary, not a traversal
    # reset.  The durable canonical graph / VM frontier above is preserved, but
    # every fresh invocation republishes the browser-facing artifacts exactly
    # once before traversal resumes.  This guarantees source changes in
    # visualization.py reach the next viewer after Ctrl+C/relaunch without
    # requiring deletion of the story graph/checkpoint.
    canonical_svg_base = _typed_media_path(output_dir / "canonical_graph_base", ".svg")
    canonical_svg_path = _typed_media_path(output_dir / "canonical_graph", ".svg")
    frozen_svg_env = str(os.environ.get("CINTERFORGE_IF_FROZEN_WORLD_SVG") or "").strip()
    frozen_svg_path = Path(frozen_svg_env).resolve() if frozen_svg_env else None

    # Prefer the already generated immutable SVG.  Runtime only asks Graphviz to
    # create geometry when no usable canonical SVG exists.  This is intentionally
    # existence-driven rather than mode-driven: standalone and embedded launches
    # share the same behavior, while maintainer machines can still generate a
    # missing asset on demand.
    if frozen_svg_path is not None and frozen_svg_path.is_file():
        canonical_svg_base.parent.mkdir(parents=True, exist_ok=True)
        _copy_file_atomic(frozen_svg_path, canonical_svg_base)
        _copy_file_atomic(frozen_svg_path, canonical_svg_path)
        initial_canonical_render = {"svg": str(canonical_svg_path)}
        print(
            f"[interactive_fiction] reused frozen canonical SVG story={story_id} source={frozen_svg_path}",
            flush=True,
        )
    elif canonical_svg_base.is_file():
        _copy_file_atomic(canonical_svg_base, canonical_svg_path)
        initial_canonical_render = {"svg": str(canonical_svg_path)}
        print(
            f"[interactive_fiction] reused runtime canonical SVG story={story_id} source={canonical_svg_base}",
            flush=True,
        )
    else:
        initial_canonical_render = render_graphviz(
            _canonical_room_dot(graph), output_dir / "canonical_graph", canonical_layout=True
        )
        canonical_svg_path = Path(initial_canonical_render["svg"])
        canonical_svg_base.parent.mkdir(parents=True, exist_ok=True)
        _copy_file_atomic(canonical_svg_path, canonical_svg_base)
    _write_state_dashboard_svg(
        graph, None, canonical_svg_base, canonical_svg_path, command="", response=""
    )
    startup_svg = _typed_media_path(output_dir / "ifplayer", ".svg")
    _extract_graph_svg_from_dashboard(canonical_svg_path, startup_svg)
    _publish_ifplayer_static_panels(graph, None, output_dir)
    startup_gltf = _write_current_gltf(graph, output_dir)
    startup_html = _write_ifplayer_html(
        output_dir, story_title=str(graph.get("title") or "Interactive Fiction")
    )
    print(
        f"[interactive_fiction] startup presentation regenerated story={story_id} "
        f"svg={startup_svg} gltf={startup_gltf} html={startup_html} "
        f"entry={output_dir / 'ifplayer.html'} "
        f"resume={'yes' if fast_resume_path.exists() or session_path.exists() else 'no'}",
        flush=True,
    )
    initial_dungeon_outputs: dict[str, str] = {}
    # Canonical artifacts exist before traversal starts.  Do not emit a traversal
    # view here: there is no traversal session yet, and using one before
    # traverse_zmachine() creates it is an ordering error.  traverse_zmachine()
    # owns live progress-frame emission; the final traversal view is written
    # below after the completed session exists.
    print(f"[interactive_fiction] graph artifact: {z_structure_path}", flush=True)
    print(f"[interactive_fiction] graph artifact: {canonical_path}", flush=True)
    print(f"[interactive_fiction] graph artifact: {initial_canonical_render.get('svg')}", flush=True)

    session = traverse_zmachine(runtime, graph, output_dir, render_frames=render_frames)
    if str(session.get("exploration_status") or "") == "interrupted":
        # Cancellation is a terminal condition for this invocation, not merely
        # for the traversal loop. The interrupt checkpoint already persisted the
        # canonical graph and native resume manifest. Returning here prevents
        # expensive semantic/Graphviz post-processing from continuing after the
        # user has cancelled, which previously made Ctrl-C appear to require
        # several presses and exposed KeyboardInterrupt tracebacks in unrelated
        # rendering code.
        return {
            "schema": "cinterforge.if.graph.build.v1",
            "pipeline_revision": PIPELINE_REVISION,
            "z_structure": str(z_structure_path),
            "canonical_graph": str(canonical_path),
            "automated_traversal": str(session_path),
            "interrupted": True,
        }
    enrich_zstructure_from_traversal(graph)
    _promote_environmental_character_actors(graph)
    graph["semantic"] = semantic_graph_view(graph)
    _refresh_first_class_locations(graph, session=session)
    _refresh_first_class_puzzles(graph)
    graph["dungeon_map"] = derive_dungeon_map(graph)

    # Rewrite all persistent artifacts with the completed traversal and learned
    # structural semantics.
    z_structure_path = write_z_structure_output(graph, output_dir)
    _write_json_atomic(canonical_path, graph)
    _write_json_atomic(session_path, session)
    canonical_render = initial_canonical_render
    _write_state_dashboard_svg(graph, None, canonical_svg_base, Path(initial_canonical_render["svg"]), command="", response="")
    command = str(session.get("last_command") or "")
    response = str(session.get("last_response") or "")
    automated_svg = _typed_media_path(output_dir / "automated_traversal", ".svg")
    current_svg = _typed_media_path(output_dir / "ifplayer", ".svg")
    _write_state_dashboard_svg(graph, session, canonical_svg_base, automated_svg, command=command, response=response)
    current_svg.parent.mkdir(parents=True, exist_ok=True)
    _extract_graph_svg_from_dashboard(automated_svg, current_svg)
    _publish_ifplayer_static_panels(graph, session, output_dir)
    # current_gltf.gltf is a structural companion to ifplayer.svg.  Live
    # player movement is carried entirely by ifplayer.js/current_movement.js,
    # so GLTF is republished only on the same major/final cadence as the SVG.
    _write_current_gltf(graph, output_dir)
    player_render = {"svg": str(automated_svg)}
    dungeon_outputs: dict[str, str] = {}
    return {
        "schema": "cinterforge.if.graph.build.v1",
        "pipeline_revision": PIPELINE_REVISION,
        "z_structure": z_structure_path,
        "canonical_graph": str(canonical_path),
        "automated_traversal": str(session_path),
        "canonical_render": canonical_render,
        "traversal_render": player_render,
        "dungeon_map": dungeon_outputs,
        "state_count": graph["analysis"].get("traversal_state_count", 0),
        "transition_count": graph["analysis"].get("traversal_transition_count", 0),
        "truncated": graph["analysis"].get("traversal_truncated", False),
        "exploration_status": graph["analysis"].get("exploration_status", "unknown"),
        "game_completed": graph["analysis"].get("game_completed", False),
        "static_object_count": graph["analysis"].get("static_object_count", 0),
        "static_property_count": graph["analysis"].get("static_property_count", 0),
        "structural_room_count": graph["analysis"].get("structural_room_count", 0),
        "structural_exit_count": graph["analysis"].get("structural_exit_count", 0),
        "property_semantics": graph["analysis"].get("property_semantics", {}),
    }


# Purpose: Generic gameplay hook: update a player overlay and optionally Graphviz-render it.
def update_player_session(graph_path: Path, session_path: Path, *, current_node: str, visited_nodes: list[str], inventory: list[str], event: dict[str, Any] | None = None, render_base: Path | None = None) -> dict[str, Any]:
    """Generic gameplay hook: update a player overlay and optionally Graphviz-render it.

    Runtime/libfizmo integration can call this after each turn without knowing
    anything about DOT or Babylon.js.
    """
    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    session = json.loads(session_path.read_text(encoding="utf-8")) if session_path.is_file() else {
        "schema": SCHEMA_SESSION, "mode": "player", "story_id": graph.get("story_id"), "visited_nodes": [], "discovered_nodes": [], "events": []
    }
    session["current_node"] = current_node
    session["visited_nodes"] = list(dict.fromkeys([*session.get("visited_nodes", []), *visited_nodes, current_node]))
    session["discovered_nodes"] = list(dict.fromkeys([*session.get("discovered_nodes", []), *session["visited_nodes"]]))
    session["inventory"] = list(inventory)
    session["updated_at"] = datetime.now(timezone.utc).isoformat()
    if event:
        session.setdefault("events", []).append(event)
    session_path.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(session_path, session)
    rendered = None
    if render_base:
        rendered = render_graphviz(graph_to_dot(graph, session=session, player_view=True), render_base)
    return {"session": str(session_path), "rendered": rendered}

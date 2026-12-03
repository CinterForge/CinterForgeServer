// =============================================================================
// CINTERFORGE IF FILE PURPOSE
// Authoring WorldData boundary. Story identity is explicit on every read/write;
// Player consumes this API rather than reading traversal presentation endpoints.
// =============================================================================
class CIFWorldData {
    static async Load(game) {
        const storyAlias=String(game||'').trim();
        if (!storyAlias) {
            throw new Error('WorldData load requires a Story alias');
        }
        if (window.CINTERFORGE_IF_STANDALONE_GAME === true) {
            const response = await fetch(CIFRuntime.storyResourceUrl(storyAlias, 'world_data.json'), {cache:'no-store'});
            const payload = await response.json();
            if (!response.ok || payload.ok === false || !payload.world_data) throw new Error('Packaged WorldData unavailable: '+storyAlias);
            return payload.world_data;
        }
        if (!window.CIFRuntime?.authoringFetch) {
            throw new Error('WorldData authoring bridge unavailable');
        }
        const response=await window.CIFRuntime.authoringFetch(
            `/host/world-data?game=${encodeURIComponent(storyAlias)}&t=${Date.now()}`,
            {cache:'no-store'}
        );
        const payload=await response.json().catch(()=>({}));
        if (!response.ok||payload.ok===false) {
            throw new Error(payload.error||`HTTP ${response.status}`);
        }
        const authoredWorldData=payload.world_data&&typeof payload.world_data==='object'
            ? payload.world_data
            : {};

        // Project Data owns authored edits, but a newly built Story may not have
        // materialized room/object/character records yet.  The generated Story
        // world_data snapshot owns structural existence.  Reconcile the two here
        // so every editor surface (Map, World Browser, Assets) sees the same
        // canonical entity roster immediately after Build.  Authored records win
        // field-by-field; generated records only supply missing structural data.
        let structuralWorldData={};
        try {
            const structuralResponse=await fetch(`./Story/world_data.json?t=${Date.now()}`,{cache:'no-store'});
            if (structuralResponse.ok) {
                const structuralPayload=await structuralResponse.json().catch(()=>({}));
                structuralWorldData=structuralPayload?.world_data&&typeof structuralPayload.world_data==='object'
                    ? structuralPayload.world_data
                    : {};
            }
        } catch (_) {
            // The authoring endpoint remains authoritative for editable state.
            // Missing generated Story data is handled by the normal topology path.
        }

        const merged={...structuralWorldData,...authoredWorldData};
        for (const kind of ['rooms','objects','characters']) {
            const structuralDataset=structuralWorldData[kind]&&typeof structuralWorldData[kind]==='object'
                ? structuralWorldData[kind]
                : {};
            const authoredDataset=authoredWorldData[kind]&&typeof authoredWorldData[kind]==='object'
                ? authoredWorldData[kind]
                : {};
            const structuralRecords=structuralDataset.records&&typeof structuralDataset.records==='object'
                ? structuralDataset.records
                : {};
            const authoredRecords=authoredDataset.records&&typeof authoredDataset.records==='object'
                ? authoredDataset.records
                : {};
            const records={};
            for (const [id,record] of Object.entries(structuralRecords)) {
                records[id]=record&&typeof record==='object'?{...record}:record;
            }
            for (const [id,record] of Object.entries(authoredRecords)) {
                const structuralRecord=records[id]&&typeof records[id]==='object'?records[id]:{};
                records[id]=record&&typeof record==='object'
                    ? {...structuralRecord,...record}
                    : record;
            }
            merged[kind]={...structuralDataset,...authoredDataset,records};
        }
        return merged;
    }

    static AssignmentDataset(game, title, worldData) {
        const alias=String(game||'').trim();
        const data=worldData&&typeof worldData==='object'?worldData:{};
        const dataset=(kind)=>{
            const value=data[kind];
            return value&&typeof value==='object'&&!Array.isArray(value)?value:{};
        };
        const records=(kind)=>{
            const value=dataset(kind).records;
            return value&&typeof value==='object'&&!Array.isArray(value)?value:{};
        };
        const rows=(kind)=>Object.entries(records(kind))
            .filter(([,record])=>record&&typeof record==='object'&&!Array.isArray(record))
            .map(([id,record])=>{
                if (!String(record.id||'').trim()) record.id=String(id);
                if (!Array.isArray(record.assets)) record.assets=[];
                return record;
            })
            .sort((left,right)=>String(left.name||left.title||left.id||'').localeCompare(String(right.name||right.title||right.id||'')));
        const base=[dataset('objects'),dataset('rooms'),dataset('characters')].find(value=>Object.keys(value).length)||{};
        const objects=rows('objects');
        const rooms=rows('rooms');
        const characters=rows('characters');
        return {
            schema:'cinterforge.ifplayer.asset-assignments.v1',
            alias,
            story_id:String(base.story_id||''),
            title:String(base.title||title||alias),
            object_count:objects.length,
            room_count:rooms.length,
            character_count:characters.length,
            objects,rooms,characters
        };
    }

    static async Save(game, worldData) {
        const storyAlias=String(game||'').trim();
        if (!storyAlias) {
            throw new Error('WorldData save requires a Story alias');
        }
        if (!worldData||typeof worldData!=='object'||Array.isArray(worldData)) {
            throw new Error('WorldData save requires a WorldData object');
        }
        if (!window.CIFRuntime?.authoringFetch) {
            throw new Error('WorldData authoring bridge unavailable');
        }
        const response=await window.CIFRuntime.authoringFetch('/host/world-save',{
            method:'POST',
            headers:{'Content-Type':'application/json'},
            body:JSON.stringify({game:storyAlias,world_data:worldData})
        });
        const payload=await response.json().catch(()=>({}));
        if (!response.ok||payload.ok===false) {
            throw new Error(payload.error||`HTTP ${response.status}`);
        }
        return payload;
    }
}

window.CIFWorldData=CIFWorldData;
console.info('[CIF World] WorldData authoring boundary loaded');

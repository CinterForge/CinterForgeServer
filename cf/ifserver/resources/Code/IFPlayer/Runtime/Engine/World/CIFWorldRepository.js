// =============================================================================
// CINTERFORGE IF FILE PURPOSE
// Canonical local Save orchestration for authored World state.
//
// Save is deliberately local-only. Cloud transfer belongs to Push/Pull/Build.
// Player retains a compatibility delegate while callers migrate to this owner.
// =============================================================================
class CIFWorldRepository {
    static async Save() {
        // Flush editor-owned live state into the in-memory authored world before
        // taking the complete local snapshot. These calls preserve the existing
        // Save behavior while moving ownership out of Player.
        if (window.CIFMapTerrain?.FlushPendingAssetSaves) {
            await CIFMapTerrain.FlushPendingAssetSaves();
        }
        if (window.CITestRegressionWorld?.current?.SaveLocalEdits) {
            await CITestRegressionWorld.current.SaveLocalEdits();
        }

        // Spatial edits are part of Story WorldData. Commit the live Map model
        // into the same in-memory documents that the repository snapshot saves.
        if (window.CIFWorldSpatial?.CommitToWorldData) {
            CIFWorldSpatial.CommitToWorldData();
        }


        if (CIFWorldStore.ifplayerFrobozzMode() && unifiedSpatialScene) {
            const saved = await CIFWorldSpatial.Save(true);
            console.log('[IFPlayer] Save World Frobozz spatial commit', { saved });
        }

        // Persist every currently loaded Story WorldData document. Save is a
        // complete local snapshot, not a dirty-record patch.
        for (const [game] of CIFWorldStore.storyEntries()) {
            const key = String(game || CIFWorldStore.activeGameKey());
            const data = worldDataByGame[key];
            if (!data) {
                continue;
            }
            if (!window.CIFWorldData?.Save) {
                throw new Error('CIF WorldData authoring boundary unavailable');
            }
            await window.CIFWorldData.Save(key, data);
        }

        if (window.CIFMapTerrain?.ConsumeCollaborationAssetPaths) {
            CIFMapTerrain.ConsumeCollaborationAssetPaths();
        }

        spatialDirty = false;
        worldDataDirty = false;
        CIFWorldStore.refreshSaveWorldButton();

        const message = 'World saved locally';
        setLiveIndicator(message);
        const footer = ifGetElementById('bottom-response');
        if (footer) {
            footer.textContent = message;
        }
        console.info('[IFPlayer] Save World local snapshot complete');
        return { ok: true, local: true };
    }
}

window.CIFWorldRepository = CIFWorldRepository;
console.info('[CIF World] CIFWorldRepository boundary loaded');

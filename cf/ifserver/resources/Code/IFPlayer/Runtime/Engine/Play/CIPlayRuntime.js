// Play runtime orchestration owns playable-build world installation and initial
// story placement. Player supplies the live scene manager and gameplay services;
// Play decides which built World is played and where story execution begins.

class CIPlayRuntime {
    static EntryWorldPosition(storyWorld) {
        const BABYLON = window.CINTERFORGE_RPG_BABYLON;
        if (!BABYLON) {
            throw new Error('Local Play requires the shared Babylon runtime');
        }
        const entryRoomId = storyWorld?.entryRoomId;
        const localEntry = entryRoomId ? storyWorld?.roomCenters?.get?.(entryRoomId) : null;
        if (!localEntry) {
            throw new Error('Local Play built Story has no canonical entry room position');
        }
        storyWorld.root?.computeWorldMatrix?.(true);
        return BABYLON.Vector3.TransformCoordinates(localEntry, storyWorld.root.getWorldMatrix());
    }

    static PlacePlayerAtStoryEntry({ storyWorld, movement, host }) {
        const BABYLON = window.CINTERFORGE_RPG_BABYLON;
        const aggregate = movement?.dummyAggregate;
        const transformNode = aggregate?.transformNode;
        if (!aggregate || !transformNode) {
            throw new Error('Local Play requires Player movement before story entry placement');
        }

        const entryPosition = this.EntryWorldPosition(storyWorld);
        aggregate.fallRecoveryEnabled = false;
        aggregate.jumpToPosition?.(entryPosition.x, entryPosition.y, entryPosition.z);
        transformNode.position.copyFrom(entryPosition);
        transformNode.rotationQuaternion = BABYLON.Quaternion.Identity();
        transformNode.rotation?.copyFromFloats?.(0, 0, 0);
        transformNode.scaling?.copyFromFloats?.(1, 1, 1);
        transformNode.computeWorldMatrix?.(true);
        aggregate.body?.setTargetTransform?.(entryPosition, BABYLON.Quaternion.Identity());
        aggregate.body?.setLinearVelocity?.(BABYLON.Vector3.Zero());
        aggregate.body?.setAngularVelocity?.(BABYLON.Vector3.Zero());

        movement.airborne = false;
        movement.groundStickApplied = false;
        movement.noGroundBeforeMs = 0;
        movement.ladderDetached = false;

        aggregate.resetToSpawn = () => {
            this.PlacePlayerAtStoryEntry({ storyWorld, movement, host });
        };

        host.Log('info', 'Local Play player placed at canonical story entry', {
            storyId: storyWorld.storyId,
            entryRoomId: storyWorld.entryRoomId,
            position: [entryPosition.x, entryPosition.y, entryPosition.z]
        });
    }

    static async Install({ manager, host } = {}) {
        if (!manager) {
            throw new Error('CIPlayRuntime requires a scene manager');
        }
        if (!host) {
            throw new Error('CIPlayRuntime requires Player host services');
        }
        if (!window.CITestStoryWorld?.Install) {
            throw new Error('CITestStoryWorld.js is not loaded');
        }

        const scene = manager.activeScene || (manager.scenes || [])[0];
        const movement = window.CINTERFORGE_RPG_MOVEMENT_CONTEXT;
        if (!scene || !movement?.dummyAggregate?.transformNode || movement.scene !== scene) {
            throw new Error('Local Play navigation was not installed through CIPlayerMovement');
        }

        // Local Play consumes the local Build snapshot. It never substitutes the
        // live authoring CIFWorld used by Local Test and never falls through to a
        // cloud/published authority.
        const mapUrl = new URL('Story/dungeon_map.json', document.baseURI).toString();
        host.Log('info', 'Local Play built Story install start', { mapUrl });
        const storyWorld = await window.CITestStoryWorld.Install({
            scene,
            mapUrl,
            standalone: true
        });
        if (!storyWorld?.root || !storyWorld.storyId) {
            throw new Error('Local Play built Story failed to install');
        }

        if (!window.CIPlayerInventory?.Install) {
            throw new Error('RPG hotbar module is not loaded');
        }
        if (!window.CIPlayerInteraction?.Install) {
            throw new Error('RPG interaction module is not loaded');
        }
        window.CIPlayerInventory.Install({ scene, world: storyWorld });
        window.CIPlayerInteraction.Install({ scene, world: storyWorld });

        this.PlacePlayerAtStoryEntry({ storyWorld, movement, host });
        movement.dummyAggregate?.activateWorldPhysics?.();
        movement.dummyAggregate.fallRecoveryEnabled = true;

        host.Log('info', 'Local Play built Story loaded', {
            storyId: storyWorld.storyId,
            rooms: storyWorld.map?.rooms?.length || 0,
            entryRoomId: storyWorld.entryRoomId
        });
        return storyWorld;
    }
}

window.CIPlayRuntime = CIPlayRuntime;

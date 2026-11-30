/*
 * CIGameState owns the live gameplay session that surrounds the interpreter.
 * WorldData is authored state. CIGameState is mutable running-game state.
 * A Game Save serializes both the interpreter history/snapshot and CIGameState.
 */
class CIGameState {
    static VERSION = 1;
    static sessions = new Map();

    static GameKey(game = null) {
        return String(game || window.CINTERFORGE_IF_CINTER_GAME || window.CINTERFORGE_IF_SELECTED_STORY || window.CINTERFORGE_IF_ACTIVE_GAME || 'world').trim() || 'world';
    }

    static Session(game = null) {
        const key = this.GameKey(game);
        if (!this.sessions.has(key)) {
            this.sessions.set(key, {
                version: this.VERSION,
                coordinateFrame: 'authored-world-v1',
                game: key,
                player: null,
                world: {},
                characters: {},
                createdAt: new Date().toISOString()
            });
        }
        return this.sessions.get(key);
    }

    static New(game = null) {
        const key = this.GameKey(game);
        this.sessions.delete(key);
        const session = this.Session(key);
        window.dispatchEvent(new CustomEvent('cinterforge-game-state-new', { detail: { game: key } }));
        return session;
    }

    static CapturePlayer({ movement = window.CINTERFORGE_RPG_MOVEMENT_CONTEXT } = {}) {
        const session = this.Session();
        const aggregate = movement?.dummyAggregate;
        const carrier = aggregate?.transformNode;
        const camera = movement?.sourceCamera;
        const target = camera?.getTarget?.();
        if (!carrier?.position || !camera?.position || !target) return session.player;

        const inventory = window.CIPlayerInventory?.current;
        const openRPGPlayer = window.CIFPlayerRPG?.OpenRPGPlayer?.();
        session.player = {
            position: carrier.position.asArray?.() || [carrier.position.x, carrier.position.y, carrier.position.z],
            rotationQuaternion: carrier.rotationQuaternion?.asArray?.() || null,
            cameraPosition: camera.position.asArray?.() || [camera.position.x, camera.position.y, camera.position.z],
            cameraTarget: target.asArray?.() || [target.x, target.y, target.z],
            flying: window.CIFPlayerInput?.IsRPGFlying?.() === true,
            firstPerson: window.CIFPlayerInput?.IsRPGFirstPerson?.() === true,
            inventory: inventory ? {
                mode: String(inventory.mode || 'inventory'),
                selected: Number(inventory.selected) || 0,
                inventorySlots: structuredClone(inventory.inventorySlots || []),
                combatSlots: structuredClone(inventory.combatSlots || []),
                offhand: structuredClone(inventory.offhand || null)
            } : null,
            health: openRPGPlayer?.health ? {
                health: Number(openRPGPlayer.health.health),
                maxHealth: Number(openRPGPlayer.health.maxHealth)
            } : null
        };
        return session.player;
    }

    static RestorePlayer({ movement = window.CINTERFORGE_RPG_MOVEMENT_CONTEXT } = {}) {
        const BABYLON = window.CINTERFORGE_RPG_BABYLON;
        const player = this.Session().player;
        const aggregate = movement?.dummyAggregate;
        const carrier = aggregate?.transformNode;
        if (!player || !BABYLON || !aggregate?.body || !carrier || !Array.isArray(player.position)) return false;

        const position = BABYLON.Vector3.FromArray(player.position);
        const rotation = Array.isArray(player.rotationQuaternion) && player.rotationQuaternion.length === 4
            ? BABYLON.Quaternion.FromArray(player.rotationQuaternion)
            : BABYLON.Quaternion.Identity();
        aggregate.fallRecoveryEnabled = false;
        aggregate.jumpToPosition?.(position.x, position.y, position.z);
        carrier.position.copyFrom(position);
        carrier.rotationQuaternion = rotation;
        carrier.computeWorldMatrix?.(true);
        aggregate.body.setTargetTransform?.(position, rotation);
        aggregate.body.setLinearVelocity?.(BABYLON.Vector3.Zero());
        aggregate.body.setAngularVelocity?.(BABYLON.Vector3.Zero());

        const camera = movement?.sourceCamera;
        if (camera && Array.isArray(player.cameraPosition) && Array.isArray(player.cameraTarget)) {
            const cameraPosition = BABYLON.Vector3.FromArray(player.cameraPosition);
            const cameraTarget = BABYLON.Vector3.FromArray(player.cameraTarget);
            camera.setTarget?.(cameraTarget);
            camera.setPosition?.(cameraPosition);
            camera.getViewMatrix?.(true);
            const look = cameraTarget.subtract(cameraPosition);
            if (look.lengthSquared() > 1e-8) {
                look.normalize();
                window.CIFPlayerInput?.SetRPGLookDirection?.(
                    Math.atan2(look.x, look.z),
                    Math.atan2(look.y, Math.max(1e-8, Math.hypot(look.x, look.z)))
                );
            }
        }
        window.CIFPlayerInput?.SetRPGFlying?.(player.flying === true);
        window.CIFPlayerInput?.SetRPGFirstPerson?.(player.firstPerson !== false);

        const inventory = window.CIPlayerInventory?.current;
        if (inventory && player.inventory) {
            inventory.inventorySlots = structuredClone(player.inventory.inventorySlots || inventory.inventorySlots);
            inventory.combatSlots = structuredClone(player.inventory.combatSlots || inventory.combatSlots);
            inventory.selected = Math.max(0, Math.min(9, Number(player.inventory.selected) || 0));
            inventory.mode = player.inventory.mode === 'combat' ? 'combat' : 'inventory';
            inventory.offhand = structuredClone(player.inventory.offhand || null);
            window.CIPlayerInventory.Render?.();
        }
        const openRPGPlayer = window.CIFPlayerRPG?.OpenRPGPlayer?.();
        if (openRPGPlayer?.health && player.health) {
            if (Number.isFinite(player.health.maxHealth)) openRPGPlayer.health.maxHealth = player.health.maxHealth;
            if (Number.isFinite(player.health.health)) openRPGPlayer.health.health = player.health.health;
        }
        aggregate.fallRecoveryEnabled = true;
        return true;
    }

    static Snapshot(game = null) {
        const session = this.Session(game);
        return structuredClone(session);
    }

    static Restore(snapshot, game = null) {
        if (!snapshot || Number(snapshot.version) !== this.VERSION) {
            throw new Error('Game Save has unsupported CIGameState data');
        }
        if (snapshot.coordinateFrame !== 'authored-world-v1') {
            throw new Error('Game Save uses an unsupported world coordinate frame');
        }
        const key = this.GameKey(game || snapshot.game);
        const restored = structuredClone(snapshot);
        restored.game = key;
        this.sessions.set(key, restored);
        window.dispatchEvent(new CustomEvent('cinterforge-game-state-restored', { detail: { game: key } }));
        return restored;
    }
}
window.CIGameState = CIGameState;

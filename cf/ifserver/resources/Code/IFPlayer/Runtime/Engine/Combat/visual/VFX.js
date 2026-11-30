/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder combat visual subsystem: VFX
 *
 * Purpose: Creates reusable projectile, particle, slash, or VFX behavior for combat and authoring previews.
 * Ownership boundary: Visual effects operate on a supplied Babylon scene and do not own scene/application lifecycle.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

import { Projectile } from './projectile.js';
import { createParticleSpriteTexture } from './ParticlePresets.js';

// Base class for all VFX effects
class BaseEffect {
    constructor(config = {}) {
        this.duration = config.duration || 1000;
        this.scene = SCENE_MANAGER.activeScene;
    }

    cast(caster, target) {
        console.warn('Base cast method called - should be implemented by child class');
    }

    cleanup() {
        // Cleanup resources
    }
}

// Projectile-based effects (like fireballs)
class ProjectileEffect extends BaseEffect {
    constructor(config) {
        super(config);
        this.growthDuration = config.growthDuration || 500;
        this.moveSpeed = config.moveSpeed || 1000;
        this.offset = config.offset || new BABYLON.Vector3(100, 0, 0);
        this.projectileClass = config.projectileClass || Projectile;
    }

    cast(caster, target) {
        const projectile = new this.projectileClass(
            this.growthDuration,
            this.moveSpeed,
            this.offset
        );
        projectile.launch(caster, target);
    }
}

// Particle-based effects (like slashes, explosions)
class ParticleEffect extends BaseEffect {
    constructor(config) {
        super(config);
        this.particleConfig = {
            capacity: config.capacity || 2000,
            textureFactory: config.textureFactory || null,
            emitRate: config.emitRate || 500,
            minSize: config.minSize || 0.1,
            maxSize: config.maxSize || 0.5,
            minLifeTime: config.minLifeTime || 0.2,
            maxLifeTime: config.maxLifeTime || 0.5,
            gravity: config.gravity || new BABYLON.Vector3(0, -9.81, 0),
            direction1: config.direction1 || new BABYLON.Vector3(-1, 1, -1),
            direction2: config.direction2 || new BABYLON.Vector3(1, 1, 1),
            color1: config.color1 || new BABYLON.Color4(1, 0.5, 0.5, 1.0),
            color2: config.color2 || new BABYLON.Color4(1, 0.5, 0, 1.0),
            colorDead: config.colorDead || new BABYLON.Color4(0, 0, 0, 0.0),
            blendMode: config.blendMode || BABYLON.ParticleSystem.BLENDMODE_ONEONE,
            updateSpeed: config.updateSpeed || 0.005
        };
    }

    createParticleSystem(emitter) {
        const system = new BABYLON.ParticleSystem("particles", this.particleConfig.capacity, this.scene);
        
        // Apply configuration
        system.particleTexture = this.particleConfig.textureFactory ? this.particleConfig.textureFactory(this.scene) : createParticleSpriteTexture(this.scene, "cinterforge-runtime-particle");
        system.emitter = emitter;
        // system.minEmitBox = new BABYLON.Vector3(emitter.position.x, emitter.position.y, emitter.position.z);
        // system.maxEmitBox = new BABYLON.Vector3(emitter.position.x, emitter.position.y, emitter.position.z);
        system.color1 = this.particleConfig.color1;
        system.color2 = this.particleConfig.color2;
        system.colorDead = this.particleConfig.colorDead;
        system.minSize = this.particleConfig.minSize;
        system.maxSize = this.particleConfig.maxSize;
        system.minLifeTime = this.particleConfig.minLifeTime;
        system.maxLifeTime = this.particleConfig.maxLifeTime;
        system.emitRate = this.particleConfig.emitRate;
        system.blendMode = this.particleConfig.blendMode;
        system.gravity = this.particleConfig.gravity;
        system.direction1 = this.particleConfig.direction1;
        system.direction2 = this.particleConfig.direction2;
        system.updateSpeed = this.particleConfig.updateSpeed;

        return system;
    }

    cast(caster, target) {
        const system = this.createParticleSystem(caster);
        system.start();
        setTimeout(() => {
            system.stop();
            this.cleanup();
        }, this.duration);
    }
}

// Effect definitions
const EFFECT_CONFIGS = {
    fireballVFX: {
        type: 'projectile',
        config: {
            growthDuration: 5000,
            moveSpeed: 1000,
            offset: new BABYLON.Vector3(100, 0, 0)
        }
    },
    slashVFX: {
        type: 'particle',
        config: {
            duration: 300,
            capacity: 2000,
            color1: new BABYLON.Color4(1, 1, 1, 1.0),
            color2: new BABYLON.Color4(0.5, 0.5, 1, 1.0),
            emitRate: 500,
            minSize: 0.1,
            maxSize: 0.3
        }
    }
    // Add more effect configurations here
};

class VFXSystem {
    constructor() {
        this.effects = new Map();
        this.initializeEffects();
    }

    initializeEffects() {
        Object.entries(EFFECT_CONFIGS).forEach(([effectId, config]) => {
            let effectClass;
            switch (config.type) {
                case 'projectile':
                    effectClass = new ProjectileEffect(config.config);
                    break;
                case 'particle':
                    effectClass = new ParticleEffect(config.config);
                    break;
                default:
                    console.warn(`Unknown effect type: ${config.type}`);
                    return;
            }
            this.register(effectId, effectClass);
        });
    }

    register(effectId, effect) {
        this.effects.set(effectId, effect);
    }

    cast(effectId, caster, target) {
        const effect = this.effects.get(effectId);
        if (effect) {
            effect.cast(caster, target);
        } else {
            console.warn(`VFX effect '${effectId}' not found`);
        }
    }
}

export const VFX = new VFXSystem();


// Fireball presentation extracted from the old Outdoor demo scene.
// This is runtime combat/VFX functionality; it has no scene/input ownership.
export function addFireball(scene, engine) {
    const orbMaterial = createFireballMaterial(scene, engine);
    const sphere = BABYLON.MeshBuilder.CreateSphere(
        "Fireball Orb",
        { diameter: 2, segments: 32 },
        scene
    );
    sphere.material = orbMaterial;
    sphere.material.backFaceCulling = true;
    sphere.material.alphaMode = BABYLON.Constants.ALPHA_COMBINE;
    sphere.material.needAlphaBlending = function () { return true; };
    createFireballTrail(scene, engine, sphere);
    return sphere;
}

function createFireballMaterial(scene, engine) {
    const orbMaterial = new BABYLON.ShaderMaterial(
        "orb",
        scene,
        { vertex: "./Runtime/Engine/Rendering/shaders/vfx/orb", fragment: "./Runtime/Engine/Rendering/shaders/vfx/orb" },
        {
            attributes: ["position", "uv"],
            uniforms: [
                "worldViewProjection", "iTime", "iResolution", "iMouse",
                "Radius", "Background", "NoiseSteps", "NoiseAmplitude",
                "NoiseFrequency", "Animation", "Color1", "Color2", "Color3", "Color4"
            ],
        }
    );
    orbMaterial.setFloat("Radius", 2.0);
    orbMaterial.setVector4("Background", new BABYLON.Vector4(0.1, 0.0, 0.0, 0.0));
    orbMaterial.setInt("NoiseSteps", 8);
    orbMaterial.setFloat("NoiseAmplitude", 0.09);
    orbMaterial.setFloat("NoiseFrequency", 1.2);
    orbMaterial.setVector3("Animation", new BABYLON.Vector3(0.0, -2.0, 0.5));
    orbMaterial.setVector4("Color1", new BABYLON.Vector4(1.0, 1.0, 1.0, 1.0));
    orbMaterial.setVector4("Color2", new BABYLON.Vector4(1.0, 0.3, 0.0, 1.0));
    orbMaterial.setVector4("Color3", new BABYLON.Vector4(1.0, 0.03, 0.0, 1.0));
    orbMaterial.setVector4("Color4", new BABYLON.Vector4(0.05, 0.02, 0.02, 1.0));

    // Do not start another engine render loop. Update shader uniforms from the
    // owning scene's render lifecycle so IFPlayer remains the render owner.
    scene.onBeforeRenderObservable.add(() => {
        orbMaterial.setFloat("iTime", performance.now() * 0.001);
        orbMaterial.setVector2(
            "iResolution",
            new BABYLON.Vector2(engine.getRenderWidth(), engine.getRenderHeight())
        );
        orbMaterial.setFloat("uAlpha", 0.5);
    });
    return orbMaterial;
}

function createFireballTrail(scene, engine, sphere) {
    const spawnPoint = new BABYLON.Vector3(154.683, 70, -281.427);
    sphere.position.copyFrom(spawnPoint);
    SHADERS["fireTrailShader"] = new BABYLON.ShaderMaterial(
        "fireTrail",
        scene,
        { vertex: "./Runtime/Engine/Rendering/shaders/vfx/trail", fragment: "./Runtime/Engine/Rendering/shaders/vfx/trail" },
        {
            attributes: ["position", "normal", "uv"],
            uniforms: ["world", "worldViewProjection", "view", "projection", "time"],
            needAlphaBlending: true,
        }
    );
    SHADERS["fireTrailShader"].transparencyMode = BABYLON.Material.MATERIAL_OPAQUE;
    const trail = new BABYLON.TrailMesh("trail", sphere, scene, 0.5, 120, true);
    trail.diameter = 0.5;
    trail.material = SHADERS["fireTrailShader"];
    trail.alphaIndex = 0;
    let time = 0;
    scene.registerBeforeRender(() => {
        time += engine.getDeltaTime() * 0.001;
        SHADERS["fireTrailShader"].setFloat("time", time);
    });
    return trail;
}

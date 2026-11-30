/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder combat visual subsystem: ParticlePresets
 *
 * Purpose: Creates reusable projectile, particle, slash, or VFX behavior for combat and authoring previews.
 * Ownership boundary: Visual effects operate on a supplied Babylon scene and do not own scene/application lifecycle.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

// CinterForge procedural particle presets.
//
// The retained OWB Effect/VFX editors previously depended on Babylon's sample
// ParticleHelper pack under /Assets/Particles.  Those sample assets are not
// part of CinterForge.  Keep the editor capability self-contained by generating
// the preview texture and particle systems directly in Babylon.

const PRESETS = Object.freeze({
  fire:             { emitRate: 420, size: 0.72, lifetime: 0.78, kind: 'fire' },
  blueFire:         { emitRate: 420, size: 0.72, lifetime: 0.78, kind: 'blueFire' },
  rain:             { emitRate: 650, size: 0.16, lifetime: 1.25, kind: 'rain' },
  smoke:            { emitRate: 180, size: 1.15, lifetime: 1.65, kind: 'smoke' },
  sun:              { emitRate: 240, size: 0.85, lifetime: 1.15, kind: 'sun' },
  sun2:             { emitRate: 320, size: 0.58, lifetime: 0.92, kind: 'sun2' },
  explosion:        { emitRate: 900, size: 0.75, lifetime: 0.62, kind: 'explosion', burst: true },
  explosionMinimal: { emitRate: 360, size: 0.55, lifetime: 0.42, kind: 'explosionMinimal', burst: true },
});

function color4(r, g, b, a = 1) { return new BABYLON.Color4(r, g, b, a); }

export function createParticleSpriteTexture(scene, name = 'cinterforge-particle-texture') {
  const texture = new BABYLON.DynamicTexture(name, {width:64, height:64}, scene, false);
  const ctx = texture.getContext();
  const gradient = ctx.createRadialGradient(32, 32, 1, 32, 32, 31);
  gradient.addColorStop(0, 'rgba(255,255,255,1)');
  gradient.addColorStop(0.35, 'rgba(255,255,255,.92)');
  gradient.addColorStop(0.72, 'rgba(255,255,255,.32)');
  gradient.addColorStop(1, 'rgba(255,255,255,0)');
  ctx.clearRect(0, 0, 64, 64);
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, 64, 64);
  texture.hasAlpha = true;
  texture.update(false);
  return texture;
}

function configureColors(system, kind) {
  switch (kind) {
    case 'blueFire':
      system.color1 = color4(0.12, 0.55, 1.0, 1);
      system.color2 = color4(0.42, 0.82, 1.0, 1);
      system.colorDead = color4(0.03, 0.08, 0.25, 0);
      break;
    case 'smoke':
      system.color1 = color4(0.42, 0.44, 0.48, 0.7);
      system.color2 = color4(0.16, 0.17, 0.19, 0.5);
      system.colorDead = color4(0.05, 0.05, 0.06, 0);
      break;
    case 'rain':
      system.color1 = color4(0.65, 0.82, 1.0, 0.8);
      system.color2 = color4(0.35, 0.62, 0.95, 0.62);
      system.colorDead = color4(0.35, 0.55, 0.9, 0);
      break;
    case 'sun':
    case 'sun2':
      system.color1 = color4(1.0, 0.92, 0.38, 1);
      system.color2 = color4(1.0, 0.48, 0.08, 0.92);
      system.colorDead = color4(1.0, 0.2, 0.0, 0);
      break;
    case 'explosion':
    case 'explosionMinimal':
      system.color1 = color4(1.0, 0.82, 0.12, 1);
      system.color2 = color4(1.0, 0.22, 0.02, 1);
      system.colorDead = color4(0.16, 0.02, 0.0, 0);
      break;
    case 'fire':
    default:
      system.color1 = color4(1.0, 0.68, 0.08, 1);
      system.color2 = color4(1.0, 0.12, 0.01, 1);
      system.colorDead = color4(0.22, 0.015, 0.0, 0);
      break;
  }
}

function configureMotion(system, kind) {
  system.minEmitBox = new BABYLON.Vector3(-0.22, 0, -0.22);
  system.maxEmitBox = new BABYLON.Vector3(0.22, 0.12, 0.22);
  system.direction1 = new BABYLON.Vector3(-0.35, 1.5, -0.35);
  system.direction2 = new BABYLON.Vector3(0.35, 2.6, 0.35);
  system.minAngularSpeed = -1.1;
  system.maxAngularSpeed = 1.1;
  system.minEmitPower = 0.7;
  system.maxEmitPower = 1.5;
  system.updateSpeed = 0.012;
  system.gravity = new BABYLON.Vector3(0, 0, 0);

  if (kind === 'smoke') {
    system.direction1 = new BABYLON.Vector3(-0.18, 0.55, -0.18);
    system.direction2 = new BABYLON.Vector3(0.18, 1.1, 0.18);
    system.minEmitPower = 0.25;
    system.maxEmitPower = 0.65;
  } else if (kind === 'rain') {
    system.minEmitBox = new BABYLON.Vector3(-6, 5, -6);
    system.maxEmitBox = new BABYLON.Vector3(6, 5, 6);
    system.direction1 = new BABYLON.Vector3(-0.08, -8.0, -0.08);
    system.direction2 = new BABYLON.Vector3(0.08, -10.0, 0.08);
    system.minEmitPower = 1;
    system.maxEmitPower = 1;
    system.gravity = new BABYLON.Vector3(0, -3.0, 0);
  } else if (kind === 'sun' || kind === 'sun2') {
    system.createSphereEmitter(kind === 'sun' ? 0.7 : 0.45, 0.35);
    system.minEmitPower = 0.25;
    system.maxEmitPower = 0.7;
  } else if (kind === 'explosion' || kind === 'explosionMinimal') {
    system.createSphereEmitter(kind === 'explosion' ? 0.45 : 0.25, 1.0);
    system.minEmitPower = kind === 'explosion' ? 4.0 : 2.2;
    system.maxEmitPower = kind === 'explosion' ? 9.0 : 4.5;
  }
}

export function particlePresetNames() { return Object.keys(PRESETS); }

export function particlePresetDefaults(name) {
  const row = PRESETS[String(name || '')] || PRESETS.fire;
  return { name: String(name || 'fire'), emitRate: row.emitRate, size: row.size, lifetime: row.lifetime };
}

export function createParticlePreset(scene, name, overrides = {}) {
  if (!scene) throw new Error('Particle preset requires a Babylon scene.');
  const presetName = Object.prototype.hasOwnProperty.call(PRESETS, name) ? name : 'fire';
  const base = PRESETS[presetName];
  const emitRate = Number(overrides.emitRate ?? base.emitRate);
  const size = Number(overrides.size ?? base.size);
  const lifetime = Number(overrides.lifetime ?? base.lifetime);

  const system = new BABYLON.ParticleSystem(`cinterforge-${presetName}`, Math.max(256, Math.ceil(emitRate * 1.5)), scene);
  const texture = createParticleSpriteTexture(scene, `cinterforge-${presetName}-particle-texture`);
  system.particleTexture = texture;
  system.emitter = new BABYLON.Vector3(0, 0.1, 0);
  system.emitRate = Math.max(1, emitRate);
  system.minSize = Math.max(0.02, size * 0.55);
  system.maxSize = Math.max(system.minSize, size * 1.35);
  system.minLifeTime = Math.max(0.05, lifetime * 0.55);
  system.maxLifeTime = Math.max(system.minLifeTime, lifetime * 1.25);
  system.blendMode = BABYLON.ParticleSystem.BLENDMODE_ADD;
  configureColors(system, base.kind);
  configureMotion(system, base.kind);

  if (base.kind === 'smoke' || base.kind === 'rain') system.blendMode = BABYLON.ParticleSystem.BLENDMODE_STANDARD;
  if (base.burst) {
    system.emitRate = 0;
    system.manualEmitCount = Math.max(12, Math.round(emitRate * 0.12));
    system.disposeOnStop = false;
  }

  const set = {
    name: presetName,
    systems: [system],
    start() {
      if (base.burst) system.manualEmitCount = Math.max(12, Math.round(emitRate * 0.12));
      system.start();
      if (base.burst) setTimeout(() => { try { system.stop(); } catch (_) {} }, 80);
    },
    stop() { try { system.stop(); } catch (_) {} },
    dispose() {
      try { system.stop(); } catch (_) {}
      try { system.dispose(); } catch (_) {}
      try { texture.dispose(); } catch (_) {}
    },
  };
  return set;
}

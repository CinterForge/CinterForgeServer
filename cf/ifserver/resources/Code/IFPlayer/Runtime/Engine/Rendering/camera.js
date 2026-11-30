/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder rendering subsystem: camera
 *
 * Purpose: Configures a focused Babylon rendering concern for the OWB RPG runtime.
 * Ownership boundary: Rendering helpers configure supplied scenes/cameras and do not own IFPlayer application state or physical input.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

// CinterForge IFPlayer camera helper.
// ---------------------------------------------------------------------------
// This module intentionally contains NO browser input ownership. CIFPlayerInput
// is the only physical keyboard/mouse owner in RPG mode. Character Editor has
// its own isolated model-drag interaction in CharacterEditor.js.

export function setupCamera(scene, target, engine) {
  if (!scene) throw new Error("setupCamera requires a Babylon scene");
  if (!target) throw new Error("setupCamera requires a target");

  const camera = new BABYLON.ArcRotateCamera(
    "arcCam",
    (3 * Math.PI) / 2,
    (3 * Math.PI) / 8,
    100,
    target.position,
    scene,
  );

  // Do not attach Babylon keyboard/mouse inputs. RPG look/mode changes are
  // driven exclusively by CIFPlayerInput/CIPlayerMovement.
  try { camera.detachControl(); } catch (_) {}

  scene.collisionsEnabled = true;
  camera.collisionRadius = new BABYLON.Vector3(0.5, 0.5, 0.5);
  camera.allowUpsideDown = false;
  camera.panningSensibility = 0;
  camera.lowerRadiusLimit = 8;
  camera.upperRadiusLimit = 656.8044;
  camera.upperBetaLimit = Math.PI / 2;
  camera.lowerBetaLimit = (Math.PI / 2) * 0.01;
  camera.alpha = 4.954;
  camera.beta = 1.05;
  camera.preferredZoom = 100;
  camera.preferredOffset = new BABYLON.Vector3(0, 0, 0);
  camera.shouldPreferredOffset = false;
  camera.shouldPrefferedZoom = true;
  camera.firstPerson = false;
  camera.defaultRadius = 8.01;
  camera.followCamera = false;
  camera.mouseLookMode = false;
  return camera;
}

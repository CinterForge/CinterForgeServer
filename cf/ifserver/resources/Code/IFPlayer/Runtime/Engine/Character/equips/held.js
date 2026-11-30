/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder character subsystem: held
 *
 * Purpose: Provides character-specific runtime behavior used by the OWB RPG scene and its retained editors.
 * Ownership boundary: Keep model/animation/health responsibilities local to the character subsystem and preserve IFPlayer as the physical-input owner.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

export default function addSword(scene, sword) {
  const childMeshes = sword.getChildMeshes();
  const specificChild = childMeshes.find((mesh) => mesh.name === "mesh");
  if (!specificChild) throw new Error("Sword2.glb has no render mesh named 'mesh'");
  specificChild.isPickable = false;
  if (specificChild.material && specificChild.material instanceof BABYLON.PBRMaterial) {
    specificChild.material._albedoColor = new BABYLON.Color3(2.7, 2.7, 2.7);
    specificChild.material.metallic = 1;
    specificChild.material.roughness = 1;
  } else {
    console.error("Sword material is not a PBRMaterial or is not assigned");
  }

  // Mixamo hands are skeleton bones, not scene meshes. The old implementation
  // searched scene.meshes for "mixamorig:RightHand", silently got undefined,
  // and still returned the unattached sword as if attachment succeeded. Resolve
  // the live player's skeleton explicitly and use Babylon's bone attachment API.
  const skeleton = (scene.skeletons || []).find((candidate) =>
    (candidate?.bones || []).some((bone) => /(?:^|:)RightHand$/i.test(String(bone?.name || "")))
  );
  if (!skeleton) throw new Error("Player Mixamo skeleton with RightHand bone not found");
  const rightHand = (skeleton.bones || []).find((bone) =>
    /(?:^|:)RightHand$/i.test(String(bone?.name || ""))
  );
  if (!rightHand) throw new Error("Player Mixamo RightHand bone not found");
  const skinnedMesh = (scene.meshes || []).find((mesh) => mesh?.skeleton === skeleton);
  if (!skinnedMesh) throw new Error("Player skinned mesh for Mixamo skeleton not found");

  RIGHT_HAND = rightHand;
  attachSwordToBone(specificChild, rightHand, skinnedMesh);
  return specificChild;
}

export function findAllMeshesByName(meshes, name) {
  let foundMeshes = [];
  meshes.forEach((mesh) => {
    if (mesh.name === name) {
      foundMeshes.push(mesh);
    }
    if (mesh.getChildren) {
      foundMeshes = foundMeshes.concat(findAllMeshesByName(mesh.getChildren(), name));
    }
  });
  return foundMeshes;
}

function attachSwordToBone(sword, rightHand, skinnedMesh) {
  let position = new BABYLON.Vector3(0, 26, 10);
  // Sword2's original OWB attachment used a 500x scale inherited from the old
  // demo-character/model-unit convention. With normalized Abe (~20 world units
  // tall) that makes the weapon longer than the player. Keep the proven hand
  // attachment/orientation, but use an Abe-scale weapon presentation instead.
  const PLAYER_SWORD_SCALE = 180;
  let scaling = new BABYLON.Vector3(PLAYER_SWORD_SCALE, PLAYER_SWORD_SCALE, PLAYER_SWORD_SCALE);
  let rotation = BABYLON.Quaternion.FromEulerAngles(
    degreesToRadians(0), // 0 degrees in radians
    degreesToRadians(100), // 100 degrees in radians
    degreesToRadians(180) // 180 degrees in radians
  );
  attachToBone(sword, rightHand, skinnedMesh, position, scaling, rotation);
}

export const degreesToRadians = (degrees) => (degrees * Math.PI) / 180;

export function attachToBone(mesh, bone, skinnedMesh, position, scaling, rotation) {
  if (!bone || !skinnedMesh) throw new Error("Bone attachment requires a bone and skinned mesh");
  if (typeof mesh.attachToBone !== "function") throw new Error("Sword mesh does not support Babylon attachToBone");
  mesh.attachToBone(bone, skinnedMesh);
  mesh.position = position;
  mesh.scaling = scaling;
  mesh.rotationQuaternion = rotation;
}

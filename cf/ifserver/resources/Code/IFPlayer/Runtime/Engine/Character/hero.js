/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder character subsystem: hero
 *
 * Purpose: Provides character-specific runtime behavior used by the OWB RPG scene and its retained editors.
 * Ownership boundary: Keep model/animation/health responsibilities local to the character subsystem and preserve IFPlayer as the physical-input owner.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

// CinterForge humanoid loader. The live RPG player uses the same standardized
// Mixamo-compatible character path as Character Editor/Character Animations. Character assets
// live in shared Builds/Assets, never inside IFPlayer.
export async function loadHeroModel(scene, character, options = {}) {
  return loadHeroModelVibe(scene, character, {
    modelUrl: String(options.modelUrl || ""),
    targetHeight: Number(options.targetHeight || 1.8),
    // Preserve the physical-player contract through this wrapper.  Dropping this
    // option silently restored the old 11-unit half-height inside loadHeroModelVibe,
    // placing a 1.8 m Abe roughly ten metres below his 1.8 m physics capsule.
    playerHalfHeight: Number(options.playerHalfHeight || 0.9),
  });
}

export async function loadHeroModelVibe(scene, character, options = {}) {
  const trace=(level,message,detail=null)=>globalThis.CINTERFORGE_RPG_TRACE?.(level,message,detail);
  const modelUrl = String(options.modelUrl || "").trim();
  if (!modelUrl) throw new Error("Character Editor requires a CinterForge/Mixamo character model.");
  trace?.('info','OWB hero ImportMeshAsync begin',{modelUrl});
  const result = await BABYLON.SceneLoader.ImportMeshAsync("", "", modelUrl, scene, undefined, ".glb");
  trace?.('info','OWB hero ImportMeshAsync resolved',{modelUrl,meshes:result.meshes?.length||0,skeletons:result.skeletons?.length||0,transformNodes:result.transformNodes?.length||0,animationGroups:result.animationGroups?.length||0});
  if (!result.meshes?.length) throw new Error(`Character model loaded no meshes: ${modelUrl}`);
  if (!result.skeletons?.length) throw new Error(`Character model has no skeleton: ${modelUrl}`);
  const skeleton = result.skeletons[0];
  const boneNames = new Set((skeleton.bones || []).map(bone => String(bone.name || "")));
  const hasMixamoRig = boneNames.has("mixamorig:Hips") || [...boneNames].some(name => /(?:^|:)Hips$/i.test(name));
  if (!hasMixamoRig) throw new Error("Character model is not on the standardized Mixamo-compatible humanoid rig (Hips bone missing).");

  // Preserve authored PBR materials. CinterForge characters keep the artist's
  // materials unless the user explicitly edits appearance.
  result.meshes.forEach(mesh => { mesh.isPickable = false; mesh.cameraCollide = false; });

  // Normalize arbitrary Mixamo exports uniformly; never distort the character.
  const root = result.meshes[0];
  let minY = Infinity, maxY = -Infinity;
  result.meshes.forEach(mesh => {
    try {
      mesh.computeWorldMatrix(true);
      const box = mesh.getBoundingInfo?.().boundingBox;
      if (!box) return;
      minY = Math.min(minY, box.minimumWorld.y); maxY = Math.max(maxY, box.maximumWorld.y);
    } catch (_) {}
  });
  const sourceHeight = maxY - minY, targetHeight = Number(options.targetHeight || 2.0);
  trace?.('info','OWB hero bounds measured',{minY:Number.isFinite(minY)?minY:null,maxY:Number.isFinite(maxY)?maxY:null,sourceHeight:Number.isFinite(sourceHeight)?sourceHeight:null,targetHeight});
  if (Number.isFinite(sourceHeight) && sourceHeight > 1e-5 && Number.isFinite(targetHeight) && targetHeight > 0)
    root.scaling.scaleInPlace(targetHeight / sourceHeight);
  // Babylon preserves a child's WORLD transform when addChild()/setParent() is
  // used.  The imported GLB is initially near world origin while the physics
  // carrier is already at its spawn height, so simply parenting the GLB leaves
  // a large negative local Y offset.  That was the source of the observed
  // carrier=+11 / Abe-bounds=-89 mismatch in ifplayer.log.
  //
  // Establish an explicit player-model contract here instead: the rendered
  // humanoid is centered over the carrier in X/Z and its feet sit at the bottom
  // of the physics capsule.  This is done from measured WORLD bounds, so it does
  // not depend on a particular GLB pivot or source-unit convention.
  character.addChild(root);
  root.computeWorldMatrix?.(true);
  for (const mesh of result.meshes) mesh.computeWorldMatrix?.(true);
  let playerMinY=Infinity, playerMinX=Infinity, playerMaxX=-Infinity, playerMinZ=Infinity, playerMaxZ=-Infinity;
  for (const mesh of result.meshes) {
    try {
      const box=mesh.getBoundingInfo?.().boundingBox;
      if(!box) continue;
      playerMinY=Math.min(playerMinY,box.minimumWorld.y);
      playerMinX=Math.min(playerMinX,box.minimumWorld.x); playerMaxX=Math.max(playerMaxX,box.maximumWorld.x);
      playerMinZ=Math.min(playerMinZ,box.minimumWorld.z); playerMaxZ=Math.max(playerMaxZ,box.maximumWorld.z);
    } catch (_) {}
  }
  const carrierWorld=character.getAbsolutePosition?.() || character.position;
  const capsuleHalfHeight=Number(options.playerHalfHeight || 0.9);
  if(Number.isFinite(playerMinY) && Number.isFinite(playerMinX) && Number.isFinite(playerMaxX) && Number.isFinite(playerMinZ) && Number.isFinite(playerMaxZ)) {
    const modelCenterX=(playerMinX+playerMaxX)/2, modelCenterZ=(playerMinZ+playerMaxZ)/2;
    const desiredFeetY=carrierWorld.y-capsuleHalfHeight;
    root.position.addInPlace(new BABYLON.Vector3(carrierWorld.x-modelCenterX, desiredFeetY-playerMinY, carrierWorld.z-modelCenterZ));
    root.computeWorldMatrix?.(true);
    for (const mesh of result.meshes) mesh.computeWorldMatrix?.(true);
    trace?.('info','OWB hero aligned to player carrier',{rootName:String(root?.name||''),carrier:{x:carrierWorld.x,y:carrierWorld.y,z:carrierWorld.z},capsuleHalfHeight,sourceFeetY:playerMinY,desiredFeetY,appliedLocalPosition:{x:root.position.x,y:root.position.y,z:root.position.z}});
  }

  // Do not replace the imported skeleton root's orientation with Identity.
  // Mixamo/GLTF assets may encode the model-basis conversion on that bone;
  // erasing it can rotate an otherwise upright character onto its face.  Root
  // translation animation is disabled to prevent animation root-motion from
  // fighting the physics carrier, while the authored/imported basis is kept.
  const rootBone = skeleton.bones?.[0];
  if (rootBone) rootBone.animations = [];
  result.animationGroups.forEach(group => group.targetedAnimations.forEach(targetedAnimation => {
    targetedAnimation.animation.enableBlending = true;
    targetedAnimation.animation.blendingSpeed = 0.9;
  }));
  return { hero: root, skeleton, skeletons: result.skeletons, transformNodes: result.transformNodes || [], animationGroups: result.animationGroups, meshes: result.meshes };
}

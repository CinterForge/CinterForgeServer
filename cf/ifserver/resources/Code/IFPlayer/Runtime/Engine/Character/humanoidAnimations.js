import { assetRelativeUrl } from "../Asset/CIFAssetRuntime.js";

/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder character subsystem: humanoidAnimations
 *
 * Purpose: Provides character-specific runtime behavior used by the OWB RPG scene and its retained editors.
 * Ownership boundary: Keep model/animation/health responsibilities local to the character subsystem and preserve IFPlayer as the physical-input owner.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

// CinterForge standardized humanoid animation contract.
// Characters provide a Mixamo-compatible skinned rig; animation clips are
// separate reusable GLBs listed by a checked-in manifest.  Retargeting is
// deterministic by normalized bone/node name and does not depend on the old
// OWB bundled-character asset or hard-coded animation filenames.

const traceAnimation=(level,message,detail=null)=>globalThis.CINTERFORGE_RPG_TRACE?.(level,message,detail);

function normalizeRigName(name) {
  return String(name || "")
    .replace(/^mixamorig[:_]?/i, "")
    .replace(/[^a-z0-9]/gi, "")
    .toLowerCase();
}

function targetMapForCharacter(characterResult) {
  const map = new Map();
  const remember = (node) => {
    if (!node) return;
    const raw = String(node.name || node.id || "");
    const normalized = normalizeRigName(raw);
    if (normalized && !map.has(normalized)) map.set(normalized, node);
  };

  (characterResult?.meshes || []).forEach(remember);
  (characterResult?.transformNodes || []).forEach(remember);
  (characterResult?.skeletons || []).forEach((skeleton) => {
    (skeleton.bones || []).forEach((bone) => {
      try { remember(bone.getTransformNode?.()); } catch (_) {}
    });
  });
  return map;
}

function isRootName(name) {
  return /^(hips|pelvis|root)$/.test(normalizeRigName(name));
}

function absoluteRuntimeURL(value) {
  const raw = String(value || "").trim();
  if (!raw) throw new Error("Runtime URL is required.");
  const base = (typeof window !== "undefined" && window.location?.href)
    ? window.location.href
    : (typeof document !== "undefined" && document.baseURI ? document.baseURI : null);
  if (!base && !/^[a-z][a-z0-9+.-]*:/i.test(raw))
    throw new Error(`Relative runtime URL has no document origin: ${raw}`);
  return new URL(raw, base || undefined).toString();
}

function clipURL(manifestUrl, relativePath) {
  return assetRelativeUrl(manifestUrl, relativePath);
}

function babylonImportLocation(urlValue) {
  const absolute = new URL(absoluteRuntimeURL(urlValue));

  // Blob URLs are already complete opaque resource URLs. Splitting a Safari
  // blob:file:///... URL into a Babylon root + filename duplicates the blob
  // identifier (root + filename) and WebKit rejects the resulting resource.
  // Pass the complete Blob URL as sceneFilename; the explicit .glb plugin
  // extension below supplies the format that the opaque URL cannot expose.
  if (absolute.protocol === "blob:") {
    return { rootUrl: "", filename: absolute.toString() };
  }

  const pathname = String(absolute.pathname || "");
  const slash = pathname.lastIndexOf("/");
  const filename = decodeURIComponent(pathname.slice(slash + 1));
  if (!filename) throw new Error(`Babylon asset URL has no filename: ${absolute}`);
  absolute.pathname = pathname.slice(0, slash + 1);
  absolute.search = "";
  absolute.hash = "";
  return { rootUrl: absolute.toString(), filename };
}

export async function loadHumanoidAnimationManifest(manifestUrl) {
  const url = absoluteRuntimeURL(manifestUrl);
  traceAnimation?.('info','OWB animation manifest fetch begin',{manifestUrl:String(manifestUrl||''),url});
  const response = await fetch(url, { cache: "no-store" });
  traceAnimation?.('info','OWB animation manifest fetch response',{url,status:response.status,ok:response.ok,contentType:String(response.headers?.get?.('content-type')||'')});
  if (!response.ok) throw new Error(`Humanoid animation manifest failed: HTTP ${response.status}`);
  const manifest = await response.json();
  traceAnimation?.('info','OWB animation manifest parsed',{url,schema:String(manifest?.schema||''),roles:Array.isArray(manifest?.required_runtime_roles)?manifest.required_runtime_roles:[],animationKeys:Object.keys(manifest?.animations||{})});
  if (manifest?.schema !== "cinterforge.humanoid-animation-contract.v1")
    throw new Error(`Unsupported humanoid animation manifest: ${manifest?.schema || "missing schema"}`);
  return manifest;
}

export async function retargetHumanoidClip(scene, characterResult, role, clipUrl) {
  const targets = targetMapForCharacter(characterResult);
  traceAnimation?.('info','OWB animation role begin',{role,clipUrl,targetCount:targets.size});
  if (!targets.size) throw new Error(`Humanoid animation ${role}: character rig has no named targets.`);

  const beforeNodes = new Set(scene.getNodes());
  const beforeGroups = new Set(scene.animationGroups);
  const { rootUrl, filename } = babylonImportLocation(clipUrl);
  let source;
  try {
    traceAnimation?.('info','OWB animation role ImportMeshAsync begin',{role,rootUrl,filename});
    source = await BABYLON.SceneLoader.ImportMeshAsync("", rootUrl, filename, scene, undefined, ".glb");
    traceAnimation?.('info','OWB animation role ImportMeshAsync resolved',{role,meshes:source?.meshes?.length||0,transformNodes:source?.transformNodes?.length||0,skeletons:source?.skeletons?.length||0,animationGroups:source?.animationGroups?.length||0});
  } catch (error) {
    throw new Error(`Humanoid animation ${role}: failed to import ${rootUrl}${filename}: ${error?.message || error}`);
  }
  const sourceNodes = scene.getNodes().filter((node) => !beforeNodes.has(node));
  const sourceGroups = scene.animationGroups.filter((group) => !beforeGroups.has(group));
  const sourceGroup = sourceGroups.find((group) => group.targetedAnimations?.length) || sourceGroups[0];
  if (!sourceGroup) throw new Error(`Humanoid animation ${role}: clip contains no AnimationGroup.`);

  const group = new BABYLON.AnimationGroup(String(role), scene);
  let mapped = 0;
  for (const targeted of sourceGroup.targetedAnimations || []) {
    const sourceName = String(targeted?.target?.name || targeted?.target?.id || "");
    const target = targets.get(normalizeRigName(sourceName));
    if (!target || !targeted?.animation) continue;
    const property = String(targeted.animation.targetProperty || "").toLowerCase();

    // CINTERFORGE RETARGETING CONTRACT
    // --------------------------------
    // Animation GLBs and character GLBs are allowed to have different authored
    // rest/bind orientations.  Copying an absolute Mixamo quaternion from the
    // animation file onto Abe therefore copies the animation file's coordinate
    // basis as well as the motion.  That is exactly how an otherwise valid Abe
    // could wind up lying on his face when Idle began.
    //
    // Retarget ROTATION DELTAS instead:
    //   source animated pose -> delta from source rest pose -> target rest pose
    // This preserves Abe's own bind/rest basis while applying the reusable clip.
    // The physics carrier owns world/root translation, so Hips/root POSITION is
    // deliberately not retargeted.  Character animation must never move the
    // physical player or redefine where the player's feet touch the world.
    if (property !== "rotationquaternion" && property !== "rotation") continue;

    // The physical/player root owns the humanoid's WORLD orientation.  Mixamo
    // clips commonly animate Hips with a source-file basis correction (often a
    // 90-degree X rotation).  Even when the rest of the clip is correctly
    // retargeted, applying that Hips rotation to a character imported from a
    // different GLB can rotate the entire skinned body onto its face/back.
    //
    // Do not animate Hips/root rotation in gameplay.  The visual root is turned
    // by CIPlayerMovement around Babylon +Y; child spine/limb bones still receive
    // all of their animation.  This makes "up" a player-runtime contract rather
    // than an accidental property of whichever Mixamo animation GLB is loaded.
    if (isRootName(sourceName) || isRootName(target?.name || target?.id)) {
      traceAnimation?.('info','OWB animation root orientation retained',{role,sourceName,targetName:String(target?.name||target?.id||'')});
      continue;
    }

    let animation = targeted.animation.clone ? targeted.animation.clone() : targeted.animation;
    if (property === "rotationquaternion") {
      const sourceTarget = targeted.target;
      const sourceRest = sourceTarget?.rotationQuaternion?.clone?.() || BABYLON.Quaternion.Identity();
      const targetRest = target?.rotationQuaternion?.clone?.() || BABYLON.Quaternion.Identity();
      const sourceRestInverse = sourceRest.clone();
      sourceRestInverse.conjugateInPlace();

      // Clone the animation before replacing keys so the imported source clip is
      // never mutated. Babylon animation keys may also carry in/out tangents;
      // preserve every field and transform only Quaternion values.
      const rebasedKeys = (animation.getKeys?.() || []).map((key) => {
        const value = key?.value;
        if (!value || typeof value.multiply !== "function") return { ...key };
        const delta = sourceRestInverse.multiply(value);
        return { ...key, value: targetRest.multiply(delta) };
      });
      if (rebasedKeys.length) animation.setKeys(rebasedKeys);
    }

    group.addTargetedAnimation(animation, target);
    mapped += 1;
  }

  sourceGroups.forEach((sourceAnimation) => { try { sourceAnimation.stop(); } catch (_) {} });
  sourceNodes.forEach((node) => {
    try { if (node !== group && typeof node.dispose === "function") node.dispose(); }
    catch (_) { try { node.setEnabled?.(false); } catch (_) {} }
  });

  if (!mapped || !group.targetedAnimations.length) {
    try { group.dispose(); } catch (_) {}
    throw new Error(`Humanoid animation ${role}: no character bones matched the clip.`);
  }
  group.stop();
  traceAnimation?.('info','OWB animation role retargeted',{role,mapped,targetedAnimations:group.targetedAnimations?.length||0});
  return { group, mapped };
}

export async function loadHumanoidAnimationContract(scene, characterResult, manifestUrl) {
  traceAnimation?.('info','OWB animation contract begin',{manifestUrl:String(manifestUrl||'')});
  const manifest = await loadHumanoidAnimationManifest(manifestUrl);
  const required = Array.isArray(manifest.required_runtime_roles) ? manifest.required_runtime_roles : [];
  if (!required.length) throw new Error("Humanoid animation manifest has no required runtime roles.");

  const groups = {};
  const mappedTargets = {};
  const errors = [];
  for (const role of required) {
    const row = manifest.animations?.[role];
    if (!row?.file) { errors.push(`${role}: manifest entry missing`); continue; }
    const resolvedClipUrl = clipURL(manifestUrl, row.file);
    try {
      const result = await retargetHumanoidClip(scene, characterResult, role, resolvedClipUrl);
      groups[role] = result.group;
      mappedTargets[role] = result.mapped;
    } catch (error) {
      const detail = `${role}: ${resolvedClipUrl}: ${error?.message || error}`;
      console.error("[ifplayer-rpg] humanoid animation contract role failed", detail);
      errors.push(detail);
    }
  }
  if (errors.length) throw new Error(`Humanoid animation contract failed: ${errors.join("; ")}`);

  // Stable OWB-facing semantic aliases.  Gameplay never needs to know the
  // source Mixamo filenames or the GLB animation-group name (usually mixamo.com).
  const anim = {
    BreathingIdle: groups.Idle,
    Running: groups.Run,
    Jump: groups.Jump,
    Roll: groups.Roll,
    SelfCast: groups.Cast,
    Combo: groups.Combo,
    Attack: groups.Attack,
  };
  traceAnimation?.('info','OWB animation contract complete',{roles:Object.keys(groups),mappedTargets});
  return { manifest, groups, anim, mappedTargets };
}

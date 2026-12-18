/*
 * CINTERFORGE MODULE PURPOSE
 * CinterForge Open World Builder runtime entry point
 *
 * Purpose: Creates the Babylon RPG base scene and owns the scene-manager lifecycle used by CIFPlayerRPG.
 * Ownership boundary: IFPlayer owns browser input, editor presentation, story/regression content, and the surrounding application lifecycle.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

// CinterForge Open World Builder runtime entrypoint.
// Owns the IFPlayer base scene and SceneManager in one module.

// Open World Builder shared runtime state. These are globalThis properties on
// purpose: retained OWB modules historically use these names as shared global
// bindings. Keeping the state here makes this entrypoint the single runtime root.
Object.assign(globalThis, {
    DEBUG: false,
    SCENE_MANAGER: {},
    RIGHT_HAND: {},
    PLAYER: {},
    DUMMY: {},
    DMGPOP: {},
    HPBAR: {},
    VFX: {},
    SHADERS: {},
    GRID: {},
    MESH_LIBRARY: {},
    GRIDS: undefined,
    TOOLS: undefined,
    targetBaseOnCameraView: true,
    FAST_RELOAD: false,
    WEBGPU: false,
    GODRAYS: undefined,
    OPTIONS: undefined,
    SKILL_BAR: undefined,
    SPELLBOOK: undefined,
    SKILL_TREE: undefined,
    CLASS: undefined,
    PLAYER_DATA: null,
    MULTIPLAYER: undefined,
    MODE: 0,
    COLOR_CORRECTION: undefined,
    PICKED_MESH: null,
    CHARACTER_DATA: null,
    SSAO_GLOBAL: null,
    SHADOW_GENERATOR: null,
    NAVIGATION_PLUGIN: null,
    CROWD: null,
    IS_IN_CONVERSATION: false,
    AUDIO_ENGINE: null,
    NPC_DATA: null,
    IS_SLIDING: false,
});

// ---------------------------------------------------------------------------
// Structured RPG diagnostics
// ---------------------------------------------------------------------------
// OWB runs inside IFPlayer rather than as a standalone page.  Route all
// lifecycle diagnostics through CIFPlayerRPG.Log when it is available so the
// same messages reach both Safari's console and CinterForge/Logs/CinterForgeServer/ifplayer.log.
// The helper intentionally serializes Babylon vectors/cameras into plain data;
// passing Babylon objects themselves to JSON.stringify can recurse or omit the
// fields we actually need during a remote Mac/Windows diagnosis.
function rpgPlainVector(value) {
    if (!value) return null;
    const x=Number(value.x), y=Number(value.y), z=Number(value.z);
    return [x,y,z].every(Number.isFinite) ? {x,y,z} : null;
}
function rpgTrace(level, message, detail=null) {
    const normalized=level==='error'?'error':(level==='warn'?'warn':'info');
    try {
        if (window.CIFPlayerRPG?.Log) window.CIFPlayerRPG.Log(normalized,message,detail);
        else console[normalized](`[ifplayer-rpg] ${message}`,detail??'');
    } catch (_) {}
}
function rpgSceneSnapshot(scene, label='scene') {
    try {
        const camera=scene?.activeCamera || null;
        const meshes=Array.isArray(scene?.meshes)?scene.meshes:[];
        const enabled=meshes.filter(mesh=>{try{return mesh?.isEnabled?.()!==false && mesh?.isVisible!==false && Number(mesh?.visibility??1)>0;}catch(_){return false;}});
        const ready=meshes.filter(mesh=>{try{return mesh?.isReady?.(true)!==false;}catch(_){return false;}});
        return {
            label,
            sceneReady:!!scene?.isReady?.(),
            renderId:Number(scene?.getRenderId?.()||0),
            meshCount:meshes.length,
            enabledMeshCount:enabled.length,
            readyMeshCount:ready.length,
            animationGroupCount:Number(scene?.animationGroups?.length||0),
            lightCount:Number(scene?.lights?.length||0),
            cameraName:String(camera?.name||''),
            cameraType:String(camera?.getClassName?.()||camera?.constructor?.name||''),
            cameraPosition:rpgPlainVector(camera?.globalPosition||camera?.position),
            cameraTarget:rpgPlainVector(camera?.getTarget?.()),
            cameraRadius:Number.isFinite(Number(camera?.radius))?Number(camera.radius):null,
            cameraAlpha:Number.isFinite(Number(camera?.alpha))?Number(camera.alpha):null,
            cameraBeta:Number.isFinite(Number(camera?.beta))?Number(camera.beta):null,
            clearColor:scene?.clearColor?{r:Number(scene.clearColor.r),g:Number(scene.clearColor.g),b:Number(scene.clearColor.b),a:Number(scene.clearColor.a)}:null,
        };
    } catch (error) {
        return {label,error:String(error?.message||error)};
    }
}
globalThis.CINTERFORGE_RPG_TRACE=rpgTrace;
globalThis.CINTERFORGE_RPG_SCENE_SNAPSHOT=rpgSceneSnapshot;

// CinterForge IFPlayer-owned RPG base scene.
// This replaces the old Open World Builder authoring scene for Build/Combat.
// It intentionally contains only runtime gameplay foundations; IFPlayer installs
// the regression/story world and owns all physical input/editor presentation.

export async function attachIFPlayerComponents(engine, existingScene = null) {
    const startedAt=performance.now();
    rpgTrace('info','RPG component attach begin',{
        babylonVersion:String(BABYLON?.Engine?.Version||BABYLON?.Engine?.version||''),
        engineClass:String(engine?.constructor?.name||''),
        webGLVersion:Number(engine?.webGLVersion||0),
        renderWidth:Number(engine?.getRenderWidth?.()||0),
        renderHeight:Number(engine?.getRenderHeight?.()||0),
    });
    // Keep the entrypoint dependency-free at module evaluation time so the shared
    // globalThis state above exists before any retained OWB module is evaluated.
    const [
        { loadHeroModel },
        { setupCamera },
        { setupPhysics },
        { loadHumanoidAnimationContract },
        { Health },
        { assetUrl },
    ] = await Promise.all([
        import('../Character/hero.js'),
        import('../Rendering/camera.js'),
        import('../Rendering/physics.js'),
        import('../Character/humanoidAnimations.js'),
        import('../Character/health.js'),
        import('../Asset/CIFAssetRuntime.js'),
    ]);
    rpgTrace('info','OWB dependencies imported',{elapsedMs:Number((performance.now()-startedAt).toFixed(1))});
    if (!existingScene) {
        throw new Error('IFPlayer RPG requires the existing live Babylon scene; creating a second scene is forbidden');
    }
    const scene = existingScene;
    if (scene.getEngine?.() !== engine) {
        throw new Error('IFPlayer RPG shared scene does not belong to the live Map engine');
    }
    rpgTrace('info', 'OWB shared Babylon scene adopted', rpgSceneSnapshot(scene,'after-shared-scene-adopt'));
    const parkedCamera = scene.activeCamera;
    const spawnPoint = new BABYLON.Vector3(0, 2, 0);
    rpgTrace('info','OWB physics setup start',{spawn:rpgPlainVector(spawnPoint),havokFactory:typeof window.HavokPhysics});
    // Test presents the complete authored Story beneath one outer 1/16 transform.
    // The player is created before that presentation root is attached, so resolve
    // the gameplay unit from the already-loaded authored Terrain root now. A Terrain
    // voxel is one local unit; its authored uniform scale, followed by the Story
    // presentation scale, is therefore the exact world size of one gameplay block.
    // Keep the player capsule, movement, camera limits, and Blockify avatar on that
    // same unit contract. Do not change the Story/Terrain transform to fit the player.
    const storyPresentationScale = 1 / 16;
    const terrainRoots = [...(scene.transformNodes || [])].filter(node =>
        node?.metadata?.cinterforgeWorldTerrain === true
    );
    let playerWorldScale = 1;
    if (terrainRoots.length) {
        const terrainScales = terrainRoots.map(node => {
            const scaling = node.scaling;
            const sx = Math.abs(Number(scaling?.x));
            const sy = Math.abs(Number(scaling?.y));
            const sz = Math.abs(Number(scaling?.z));
            if (![sx, sy, sz].every(Number.isFinite) || sx <= 0 || sy <= 0 || sz <= 0) {
                throw new Error(`IFPlayer RPG Terrain has invalid authored scale: ${node?.name || 'unnamed Terrain'}`);
            }
            const epsilon = 1e-6;
            if (Math.abs(sx - sy) > epsilon || Math.abs(sx - sz) > epsilon) {
                throw new Error(`IFPlayer RPG Terrain must use uniform scale: ${node?.name || 'unnamed Terrain'}`);
            }
            return sx * storyPresentationScale;
        });
        const firstScale = terrainScales[0];
        if (terrainScales.some(scale => Math.abs(scale - firstScale) > 1e-6)) {
            throw new Error('IFPlayer RPG cannot resolve one player scale from differently scaled Story Terrain roots');
        }
        playerWorldScale = firstScale;
    }
    if (!Number.isFinite(playerWorldScale) || playerWorldScale <= 0) {
        throw new Error(`IFPlayer RPG resolved invalid gameplay player scale: ${playerWorldScale}`);
    }
    rpgTrace('info', 'OWB player gameplay scale resolved', {
        storyPresentationScale,
        playerWorldScale,
    });

    const { character, dummyAggregate } = await setupPhysics(scene, spawnPoint, { playerWorldScale });
    rpgTrace('info','OWB physics setup complete',{
        characterPosition:rpgPlainVector(character?.position),
        bodyPosition:rpgPlainVector(dummyAggregate?.transformNode?.getAbsolutePosition?.()||dummyAggregate?.transformNode?.position),
        physicsEngine:String(scene?.getPhysicsEngine?.()?.getPhysicsPluginName?.()||scene?.getPhysicsEngine?.()?.getPhysicsPlugin?.()?.name||''),
        physicsEnabled:!!scene?.isPhysicsEnabled?.(),
    });
    const camera = setupCamera(scene, character, engine);
    rpgTrace('info','OWB camera setup complete',rpgSceneSnapshot(scene,'after-camera-setup'));
    camera.collisionRadius = new BABYLON.Vector3(
        0.35 * playerWorldScale,
        0.35 * playerWorldScale,
        0.35 * playerWorldScale
    );
    camera.maxZ = 20000;
    camera.upperRadiusLimit = 24 * playerWorldScale;

    // Visual bindings are optional while a Story World is being authored. The
    // physics carrier is the gameplay authority; an unbound/unavailable hero or
    // animation asset must not prevent Map/Test from loading the rest of the
    // World. Keep the failure visible in diagnostics instead of inventing a
    // fallback asset.
    let characterResult={
        hero:character,
        meshes:[],
        skeletons:[],
        transformNodes:[],
        animationGroups:[],
    };
    let hero=character;
    let anim={};
    try {
        const resolvedCharacter = await window.CIFPlayerRPG.ResolveRPGAsset('defaultCharacter', { blockifyOnly: true });
        const characterModelUrl = resolvedCharacter.modelUrl;
        rpgTrace('info','OWB hero UCI resolved',{
            uci:resolvedCharacter.uci,
            representation:'block',
            modelUrl:characterModelUrl
        });
        const extension=/\.gltf(?:$|[?#])/i.test(characterModelUrl)?'.gltf':'.glb';
        const imported=await BABYLON.SceneLoader.ImportMeshAsync('', '', characterModelUrl, scene, undefined, extension);
        const visualRoot=(imported.meshes||[])[0]||(imported.transformNodes||[])[0]||null;
        if (!visualRoot) throw new Error('Default character Blockify UCI loaded no scene node');
        visualRoot.parent=character;
        // The Blockify avatar is authored at the same nominal 1.8-unit player size
        // as the physics capsule. Scale the complete imported hierarchy uniformly so
        // the visible player and physical player remain the same size.
        visualRoot.scaling?.scaleInPlace?.(playerWorldScale);
        visualRoot.position.copyFromFloats?.(0,-0.8*playerWorldScale,0);
        visualRoot.isPickable=false;
        for (const mesh of imported.meshes||[]) mesh.isPickable=false;
        characterResult={
            hero:character,
            meshes:imported.meshes||[],
            skeletons:[],
            transformNodes:imported.transformNodes||[],
            animationGroups:[]
        };
        hero=character;
        anim={};
        rpgTrace('info','OWB Blockify hero load complete',{uci:resolvedCharacter.uci,meshCount:Number(imported.meshes?.length||0)});
        rpgTrace('info','OWB Blockify hero uses static Map/Test presentation; original animation assets not loaded');
    } catch (visualAssetError) {
        rpgTrace('warn','OWB player visual assets unavailable; continuing with physics carrier',{
            error:visualAssetError instanceof Error?visualAssetError.message:String(visualAssetError||''),
        });
    }
    if (!window.CIPlayerMovement?.Install)
        throw new Error('[ifplayer-rpg] CIPlayerMovement is required by the IFPlayer base scene');
    rpgTrace('info','OWB movement install start',{hasInstaller:typeof window.CIPlayerMovement?.Install==='function'});
    window.CIPlayerMovement.Install({scene, character, camera, hero, anim, engine, dummyAggregate, playerVisualNodes:[...(characterResult.meshes||[]),...(characterResult.transformNodes||[])]});
    rpgTrace('info','OWB movement install complete',{
        movementContext:!!window.CINTERFORGE_RPG_MOVEMENT_CONTEXT,
        playerPosition:rpgPlainVector(dummyAggregate?.transformNode?.getAbsolutePosition?.()||dummyAggregate?.transformNode?.position),
        activeCamera:String(scene?.activeCamera?.name||''),
    });

    character.health = new Health('Hero', 100, dummyAggregate);
    character.health.rotationCheck = hero;
    character.health.rangeCheck = character;
    PLAYER = character;
    DUMMY = dummyAggregate;
    window.DUMMY_AGGREGATE = dummyAggregate;
    window.PLAYER = character;

    // RPG is a component layer. It does not own scene lighting, clear color,
    // active-camera selection, world geometry, or render-loop policy.
    if (parkedCamera) scene.activeCamera = parkedCamera;

    scene.onBeforeRenderObservable.add(() => {
        try {
            if (dummyAggregate.fallRecoveryEnabled!==false && dummyAggregate.body?.transformNode?._absolutePosition?.y < -180) dummyAggregate.resetToSpawn?.();
        } catch (_) {}
    });

    // Emit the first few rendered frames.  A scene can finish construction yet
    // still draw only clearColor if the active camera, viewport, or mesh state is
    // wrong; these bounded samples distinguish that from an asset-load failure.
    let diagnosticFrames=0;
    scene.onAfterRenderObservable.add(()=>{
        if(diagnosticFrames>=3) return;
        diagnosticFrames+=1;
        rpgTrace('info',`OWB rendered frame ${diagnosticFrames}`,{
            ...rpgSceneSnapshot(scene,`render-frame-${diagnosticFrames}`),
            playerPosition:rpgPlainVector(dummyAggregate?.transformNode?.getAbsolutePosition?.()||dummyAggregate?.transformNode?.position),
            canvasWidth:Number(engine?.getRenderingCanvas?.()?.width||0),
            canvasHeight:Number(engine?.getRenderingCanvas?.()?.height||0),
            clientWidth:Number(engine?.getRenderingCanvas?.()?.clientWidth||0),
            clientHeight:Number(engine?.getRenderingCanvas?.()?.clientHeight||0),
        });
    });
    rpgTrace('info','RPG component attach complete',{
        elapsedMs:Number((performance.now()-startedAt).toFixed(1)),
        ...rpgSceneSnapshot(scene,'createIFPlayer-complete'),
    });
    return scene;
}

export class COpenWorldSceneManager {
  constructor(canvasId, sharedWorld = null) {
    if (!sharedWorld?.engine || !sharedWorld?.scene || !sharedWorld?.canvas) {
      throw new Error('IFPlayer SceneManager requires the live Babylon world; standalone engine/scene creation is forbidden');
    }
    this.sharedWorld = sharedWorld;
    this.canvas = sharedWorld.canvas;
    this.engine = sharedWorld.engine;
    this.ownsEngine = false;
    if (sharedWorld.scene.getEngine?.() !== this.engine) {
      throw new Error('IFPlayer live scene/engine ownership mismatch');
    }
    rpgTrace('info','OWB SceneManager adopted live world',{canvasId,clientWidth:this.canvas.clientWidth,clientHeight:this.canvas.clientHeight,babylonVersion:String(BABYLON?.Engine?.Version||''),meshCount:Number(sharedWorld.scene.meshes?.length||0)});

    rpgTrace('info','OWB shared engine adopted',{webGLVersion:this.engine.webGLVersion,renderWidth:this.engine.getRenderWidth?.(),renderHeight:this.engine.getRenderHeight?.(),hardwareScalingLevel:this.engine.getHardwareScalingLevel?.()});
    this.guiTextures = new Map();
    this.scenes = [];
    this.activeScene = null;
    this.sceneCreators = {
      ifplayer: attachIFPlayerComponents,
    };
  }

  async attachComponents(componentInstaller = attachIFPlayerComponents) {
    if (this.activeScene === this.sharedWorld.scene && this.componentsAttached === true) {
      return this.activeScene;
    }
    const scene = await componentInstaller(this.engine, this.sharedWorld.scene);
    if (scene !== this.sharedWorld.scene) {
      throw new Error('RPG component installer attempted to replace CIFWorld scene');
    }
    this.scenes = [scene];
    this.activeScene = scene;
    this.componentsAttached = true;
    rpgTrace('info', 'RPG components attached to live CIFWorld', rpgSceneSnapshot(scene, 'component-attach'));
    return scene;
  }

  async loadScene(sceneCreationFunction) {
    const name=String(sceneCreationFunction?.name||'anonymous');
    rpgTrace('info','OWB SceneManager.loadScene begin',{creator:name,existingSceneCount:this.scenes.length});
    const scene = await sceneCreationFunction(this.engine, this.sharedWorld?.scene || null);
    scene.damagePopupAnimationGroup = new BABYLON.AnimationGroup("popupAnimation", scene);
    this.scenes.push(scene);
    rpgTrace('info','OWB SceneManager.loadScene complete',{creator:name,sceneIndex:this.scenes.length-1,...rpgSceneSnapshot(scene,'manager-load-complete')});
    // this.guiTextures.set(scene, new BABYLON.GUI.AdvancedDynamicTexture.CreateFullscreenUI("UI", true, scene));
    // this.activeGUI = this.guiTextures.get(this.activeScene);

    return scene;
  }

  async switchToScene(index) {
    rpgTrace('info','OWB SceneManager.switchToScene begin',{index,sceneCount:this.scenes.length,hadActiveScene:!!this.activeScene});
    if (this.activeScene) {
      // IFPlayer owns one persistent render loop. A mode/view transition must never
      // stop it or switch to a different Babylon scene.
      if (DEBUG) this.activeScene.debugLayer.hide();
      //   this.activeScene.dispose(); // Optional: dispose only if not planning to return to this scene
      // stop all sounds.
      try { this.activeScene.activeCamera?.sound?.stopAll?.(); } catch (_) {}
    }
    this.activeScene = this.scenes[index];
    if(!this.activeScene) throw new Error(`SceneManager scene index out of range: ${index}`);
    // this.activeGUI = this.guiTextures.get(this.activeScene);
    let frameCount=0;
    if (this.ownsEngine) {
      this.engine.runRenderLoop(() => {
        frameCount+=1;
        try { this.activeScene.render(); }
        catch(error){
          rpgTrace('error','OWB render loop exception',{frame:frameCount,error:String(error?.stack||error?.message||error),...rpgSceneSnapshot(this.activeScene,'render-exception')});
          throw error;
        }
      });
    }
    rpgTrace('info','OWB SceneManager.switchToScene active',{index,...rpgSceneSnapshot(this.activeScene,'switch-active'),renderWidth:this.engine.getRenderWidth?.(),renderHeight:this.engine.getRenderHeight?.()});

    // load scene ambience
    if (this.activeScene.activeCamera?.sound?.ambience) {
      this.activeScene.activeCamera.sound.ambience.play();
    }
    if (this.activeScene.activeCamera?.sound?.music) {
      this.activeScene.activeCamera.sound.music.play();
    }
    if (DEBUG) this.activeScene.debugLayer.show();
    // Update URL with current scene
    // this.updateUrlWithScene(index);
  }
  // Add this new method to update the URL
  updateUrlWithScene(sceneIndex) {
    // Find the scene name by index
    const sceneNames = Object.keys(this.sceneCreators);
    const currentSceneName = sceneNames[sceneIndex];

    if (currentSceneName) {
      const url = new URL(window.location);
      url.searchParams.set("scene", currentSceneName);

      // Update URL without reloading the page
      window.history.replaceState({}, "", url);
    }
  }

  // todo map of scenes near the current scene
  // in this case, just load starting zone
  async start() {
    const urlParams = new URLSearchParams(window.location.search);

    const debugParam = urlParams.get("debug");
    if (debugParam === "true") {
      DEBUG = true;
    }

    const sceneParam = urlParams.get("scene");
    const defaultScene = this.sceneCreators[sceneParam] || this.sceneCreators.ifplayer;
    // this.setupScreenResolutionFromUrl(urlParams.get("res"));
    // console.log("res", urlParams.get("res"));
    if (urlParams.get("res") !== null) this.setupScreenResolutionFromUrl(urlParams.get("res"));

    await this.loadScene(defaultScene);
    await this.switchToScene(0);
    this.canvas.focus();

    window.addEventListener("resize", () => {
      this.engine.resize();
    });

    if (urlParams.get("mode")) this.setupPlayModeFromUrl(urlParams.get("mode"));

    let timeout = 100;
    if (!FAST_RELOAD) timeout = 2500;
    setTimeout(() => {
      this.canvas.classList.add("visible");
    }, timeout);

    const endTime = performance.now();
    const sceneLoadTime = endTime - startTime;
    const sceneOnly = sceneLoadTime - domLoadTime;
    console.log(`Scene loaded in ${sceneLoadTime.toFixed(2)} milliseconds`);
    console.log(`Scene minus dom ${sceneOnly.toFixed(2)} milliseconds`);


    const loading = document.getElementById("loading");
    if (loading) {
      loading.style.opacity = 0;
      setTimeout(() => {
        loading.style.display = "none";
      }, 1000);
    }
  }

  //setup playmode
  setupPlayModeFromUrl(mode) {
    setTimeout(() => {
      // start in adventure mode if mode=play
      // MODE = 1; // adventure mode
      MODE = parseInt(mode);
    }, 1000);
  }
  setupScreenResolutionFromUrl(value) {
    setTimeout(() => {
      // console.log("res", parseInt(value));
      this.engine.setHardwareScalingLevel(parseInt(value));
    }, 1000);
  }
}

// Compatibility name retained for the existing IFPlayer loader and retained OWB
// editor pages. New code should use the descriptive COpenWorldSceneManager name.
export const SceneManager = COpenWorldSceneManager;
export default COpenWorldSceneManager;

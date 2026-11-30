import { HAVOK_WASM_BASE64 } from '../../Libs/HavokPhysics_wasm.js';
/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder rendering subsystem: physics
 *
 * Purpose: Configures a focused Babylon rendering concern for the OWB RPG runtime.
 * Ownership boundary: Rendering helpers configure supplied scenes/cameras and do not own IFPlayer application state or physical input.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

export async function setupPhysics(scene, spawnPoint, { playerWorldScale = 1.0 } = {}) {
  const trace=(level,message,detail=null)=>globalThis.CINTERFORGE_RPG_TRACE?.(level,message,detail);
  trace?.('info','OWB Havok factory call start',{spawn:{x:Number(spawnPoint?.x),y:Number(spawnPoint?.y),z:Number(spawnPoint?.z)},factoryType:typeof HavokPhysics});
  const normalGravity = new BABYLON.Vector3(0, -100.81, 0);
  const heavyGravity = new BABYLON.Vector3(0, -200, 0);

  // scene.enablePhysics(normalGravity, new BABYLON.CannonJSPlugin());
  // scene.physicsEnabled = false;
  // Havok's Emscripten loader otherwise derives HavokPhysics.wasm from the
  // document/script context. IFPlayer owns Havok under Runtime/Libs, not under
  // Open World Builder. Resolve the binary against the IFPlayer publication
  // root so editor HTTP and standalone Player use the same packaged artifact.
  const havokWasmUrl = new URL('../../Libs/HavokPhysics.wasm', import.meta.url).href;
  trace?.('info','OWB Havok wasm resolved',{url:havokWasmUrl});
  const havokOptions = {
    locateFile(path) {
      return String(path || '').endsWith('.wasm') ? havokWasmUrl : new URL(String(path || ''), import.meta.url).href;
    }
  };
  // Browsers do not fetch sibling wasm from a file:// document. The Pack ships
  // the exact same Havok binary as a generated JS byte resource so direct-file
  // Player execution can hand Emscripten the bytes without a hidden HTTP host.
  if (globalThis.location?.protocol === 'file:') {
    const raw = atob(HAVOK_WASM_BASE64);
    const bytes = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i += 1) bytes[i] = raw.charCodeAt(i);
    // Safari does not permit Emscripten's fetch/XHR path for sibling file://
    // resources. Instantiate the exact packaged Havok bytes directly through
    // Emscripten's supported instantiateWasm hook; no HTTP fallback is involved.
    havokOptions.wasmBinary = bytes;
    havokOptions.instantiateWasm = (imports, receiveInstance) => {
      WebAssembly.instantiate(bytes, imports).then(result => {
        receiveInstance(result.instance, result.module);
      }).catch(error => {
        trace?.('error','OWB Havok direct wasm instantiate failed',{error:String(error?.message||error)});
        throw error;
      });
      return {};
    };
    trace?.('info','OWB Havok wasm using packaged file bytes',{bytes:bytes.byteLength});
  }
  const havokInstance = await HavokPhysics(havokOptions);
  trace?.('info','OWB Havok factory resolved',{hasInstance:!!havokInstance,hasBodySetPosition:typeof havokInstance?.HP_Body_SetPosition==='function'});
  const havokPlugin = new BABYLON.HavokPlugin(true, havokInstance);
  scene.enablePhysics(new BABYLON.Vector3(0, -9.8, 0), havokPlugin);
  // Keep the Havok world stepping while asynchronous scene content is built.
  // Static world colliders must be allowed to enter Havok before the player is
  // released.  The PLAYER BODY, not the whole physics scene, is held kinematic
  // until Testing Grounds has loaded, collision has been installed, and the
  // authored spawn has been resolved.  Disabling scene.physicsEnabled here
  // also prevents locomotion velocity writes from ever advancing the player.
  scene.physicsEnabled = true;
  trace?.('info','OWB Havok plugin initialized; player held for world load',{pluginName:String(scene.getPhysicsEngine?.()?.getPhysicsPluginName?.()||havokPlugin?.name||'Havok'),isPhysicsEnabled:!!scene.isPhysicsEnabled?.(),physicsStepping:scene.physicsEnabled!==false});

  const resolvedPlayerWorldScale = Number(playerWorldScale);
  if (!Number.isFinite(resolvedPlayerWorldScale) || resolvedPlayerWorldScale <= 0) {
    throw new Error(`[ifplayer-rpg] invalid player world scale: ${playerWorldScale}`);
  }
  const playerCapsuleRadius = 0.45 * resolvedPlayerWorldScale;
  const playerCapsuleHeight = 1.8 * resolvedPlayerWorldScale;
  let dummyPhysicsRoot = BABYLON.MeshBuilder.CreateCapsule("dummyPhysicsRoot", { radius: playerCapsuleRadius, height: playerCapsuleHeight }, scene);
  // let dummyPhysicsRoot = BABYLON.MeshBuilder.CreateCapsule("dummyPhysicsRoot", { radius: 10, height: 22, width: 100 }, scene);
  // var dummyPhysicsRoot = new BABYLON.MeshBuilder.create("dummyPhysicsRoot", {size: 1, height: 2, width: 1}, scene);
  // dummyPhysicsRoot.addChild(newMeshes[0]);
  // DummyPhysicsRoot Visibility Change to 0 to Hide
  // let dummyPhysicsRoot = BABYLON.MeshBuilder.CreateCapsule("dummyPhysicsRoot", { radius: 5, height: 22, width: 100 }, scene);
  // Keep inherited visibility at 1 so the real player model parented under this
  // physics root remains renderable. Hiding the capsule with visibility=0 also
  // hides every child mesh in Babylon, which made Abe disappear in gameplay.
  // Make only the capsule surface transparent instead.
  dummyPhysicsRoot.visibility = 1.0;
  dummyPhysicsRoot.isPickable = false;
  const dummyPhysicsMaterial = new BABYLON.StandardMaterial("dummyPhysicsRootMaterial", scene);
  dummyPhysicsMaterial.alpha = 0.0;
  dummyPhysicsMaterial.disableDepthWrite = true;
  dummyPhysicsRoot.material = dummyPhysicsMaterial;
  dummyPhysicsRoot.position.copyFrom(spawnPoint);

  // The player capsule is a velocity-driven character controller. Surface friction on
  // the capsule must stay at zero: with Havok friction enabled, pressing into a
  // vertical wall couples that contact into the Y axis and can cancel a jump.
  // Ground traction is authored by CIPlayerMovement, not contact friction.
  var dummyAggregate = new BABYLON.PhysicsAggregate(dummyPhysicsRoot, BABYLON.PhysicsShapeType.CAPSULE, { mass: 500, restitution: 0.0, friction: 0.0, stepOffset: 1.5 * resolvedPlayerWorldScale }, scene);
  trace?.('info','OWB player PhysicsAggregate created',{hasBody:!!dummyAggregate?.body,hasPluginData:!!dummyAggregate?.body?._pluginData,shapeType:'CAPSULE'});
  dummyAggregate.body.setMotionType(BABYLON.PhysicsMotionType.ANIMATED);
  // movePlayer(dummyAggregate);
  dummyAggregate.body.setCollisionCallbackEnabled(true);
  dummyAggregate.body.setMassProperties({
    inertia: new BABYLON.Vector3(0, 0, 0),
  });
  dummyAggregate.body.setGravityFactor(1);
  // dummyAggregate.body.setLinearDamping(0.9);

  havokInstance.HP_Body_SetPosition(dummyAggregate.body._pluginData.hpBodyId, [spawnPoint.x, spawnPoint.y, spawnPoint.z]);
  trace?.('info','OWB player physics body positioned',{hpBodyId:String(dummyAggregate.body?._pluginData?.hpBodyId??''),spawn:{x:spawnPoint.x,y:spawnPoint.y,z:spawnPoint.z}});
  // World installers may hold fall recovery off until their authored ground is
  // loaded and support has been verified. The bootstrap body starts above an
  // intentionally empty scene, so treating that temporary fall as a gameplay
  // death/reset creates a permanent respawn loop.
  dummyAggregate.playerWorldScale = resolvedPlayerWorldScale;
  dummyAggregate.physicsHalfHeight = playerCapsuleHeight * 0.5;
  dummyAggregate.physicsRadius = playerCapsuleRadius;
  dummyAggregate.fallRecoveryEnabled = false;
  dummyAggregate.worldPhysicsReady = false;
  dummyAggregate.activateWorldPhysics = function () {
    if (dummyAggregate.worldPhysicsReady) return;
    dummyAggregate.body.setLinearVelocity?.(BABYLON.Vector3.Zero());
    dummyAggregate.body.setAngularVelocity?.(BABYLON.Vector3.Zero());
    dummyAggregate.body.setMotionType(BABYLON.PhysicsMotionType.DYNAMIC);
    dummyAggregate.worldPhysicsReady = true;
    trace?.('info','OWB player physics released after world load',{physicsStepping:scene.physicsEnabled!==false,motionType:'DYNAMIC'});
  };
  dummyAggregate.resetToSpawn = function () {
    havokInstance.HP_Body_SetPosition(dummyAggregate.body._pluginData.hpBodyId, [spawnPoint.x, spawnPoint.y, spawnPoint.z]);
    dummyAggregate.body.setLinearVelocity?.(BABYLON.Vector3.Zero());
    dummyAggregate.body.setAngularVelocity?.(BABYLON.Vector3.Zero());
  };

  dummyAggregate.jumpToY = function (y) {
    havokInstance.HP_Body_SetPosition(dummyAggregate.body._pluginData.hpBodyId, [dummyAggregate.body.transformNode._absolutePosition.x, y, dummyAggregate.body.transformNode._absolutePosition.z]);
  };

  dummyAggregate.jumpToSpawn = function () {
    havokInstance.HP_Body_SetPosition(dummyAggregate.body._pluginData.hpBodyId, [0, 0, 0]);
  };

  dummyAggregate.jumpToPosition = function (x, y, z) {
    havokInstance.HP_Body_SetPosition(dummyAggregate.body._pluginData.hpBodyId, [x, y, z]);
  };

  dummyAggregate.current = function (currentStrength) {
    //
    const moveDirection = new BABYLON.Vector3(dummyAggregate.body.getLinearVelocity().x, dummyAggregate.body.getLinearVelocity().y - 25, dummyAggregate.body.getLinearVelocity().z + currentStrength);
    dummyAggregate.body.setLinearVelocity(moveDirection);
    // havokInstance.HP_Body_SetPosition(dummyAggregate.body._pluginData.hpBodyId, [dummyAggregate.body.transformNode._absolutePosition.x, dummyAggregate.body.transformNode._absolutePosition.y, dummyAggregate.body.transformNode._absolutePosition.z + currentStrength]);
  };

  dummyAggregate.waterMovement = function () {
    //
    // const moveDirection = new BABYLON.Vector3(dummyAggregate.body.getLinearVelocity().x, dummyAggregate.body.getLinearVelocity().y - 25, dummyAggregate.body.getLinearVelocity().z + currentStrength);
    // dummyAggregate.body.setLinearVelocity(moveDirection);
    dummyAggregate.body.setGravityFactor(1);
    // havokInstance.HP_Body_SetPosition(dummyAggregate.body._pluginData.hpBodyId, [dummyAggregate.body.transformNode._absolutePosition.x, dummyAggregate.body.transformNode._absolutePosition.y, dummyAggregate.body.transformNode._absolutePosition.z + currentStrength]);
  };

  dummyAggregate.normalMovement = function () {
    //
    dummyAggregate.body.setGravityFactor(1);
  };

  // dummyAggregate.body.setAxisFriction(BABYLON.HavokPlugin.LockConstraint, BABYLON.HavokPlugin.LINEAR_Y, 0);
  // camera.position.copyFrom(dummyPhysicsRoot.position)
  // dummyPhysicsRoot.setDirection(camera.getForwardRay().direction)

  // const observable = dummyAggregate.body.getCollisionObservable();
  // const observer = observable.add((collisionEvent) => {
  //     if(lflag){
  //          console.log(collisionEvent)
  //         lflag = false;
  //     }
  // });

  IS_SLIDING = false;
  let slideCooldown = false;
  const SLIDE_DURATION = 800; // milliseconds
  const SLIDE_COOLDOWN = 1500; // milliseconds
  const SLIDE_SPEED_MULTIPLIER = 2.5;
  const SLIDE_SPEED = 10;
  const ORIGINAL_HEIGHT = 22; // original capsule height
  const SLIDE_HEIGHT = 12; // reduced height during slide

  dummyAggregate.startSlide = function () {
    if (IS_SLIDING || slideCooldown) return;

    IS_SLIDING = true;

    // Reduce height during slide
    dummyPhysicsRoot.scaling.y = SLIDE_HEIGHT / ORIGINAL_HEIGHT;

    // Get the forward direction based on mesh rotation
    const forward = dummyPhysicsRoot.forward;

    // Apply slide velocity
    const moveDirection = new BABYLON.Vector3(forward.x * SLIDE_SPEED, dummyAggregate.body.getLinearVelocity().y, forward.z * SLIDE_SPEED);

    dummyAggregate.body.setLinearVelocity(moveDirection);

    // Temporarily reduce linear damping for a smoother slide
    dummyAggregate.body.setLinearDamping(0.1);
    // dummyAggregate.body.setGravityFactor(1);
    // dummyAggregate.body.setParam("friction", 0.1);
    // End slide after duration
    setTimeout(() => {
      dummyAggregate.body.setGravityFactor(1);
      IS_SLIDING = false;
      dummyPhysicsRoot.scaling.y = 1;
      dummyAggregate.body.setLinearDamping(0.9); // Reset to original damping

      // Start cooldown
      slideCooldown = true;
      setTimeout(() => {
        slideCooldown = false;
      }, SLIDE_COOLDOWN);
    }, SLIDE_DURATION);
  };

  const SLIDE_ANGLE_THRESHOLD = 45;
  const SLIDE_FORCE_MAGNITUDE = 10000;

  // // setTimeout(() => {
  //   scene.onBeforePhysicsObservable.add(() => {
  //     // Raycast down
  //     const origin = dummyPhysicsRoot.position.add(new BABYLON.Vector3(0, 1, 0));
  //     if (!pick.hit) {
  //       return;
  //     }

  //     const normal = pick.getNormal(true);
  //     const cosA = BABYLON.Vector3.Dot(normal, BABYLON.Vector3.Up());
  //     const slopeDeg = Math.acos(cosA) * (180 / Math.PI);

  //     if (slopeDeg > SLIDE_ANGLE_THRESHOLD) {
  //       // compute downhill dir
  //       const downhill = BABYLON.Vector3.Cross(normal, BABYLON.Vector3.Cross(BABYLON.Vector3.Up(), normal)).normalize();

  //       // apply force
  //       // if (IS_SLIDING) {
  //       havokInstance.HP_Body_ApplyForce(dummyAggregate.body._pluginData.hpBodyId, [downhill.x * SLIDE_FORCE_MAGNITUDE, downhill.y * SLIDE_FORCE_MAGNITUDE, downhill.z * SLIDE_FORCE_MAGNITUDE]);
  //       // optional: tweak friction/gravity
  //       // dummyAggregate.body.setParam("friction", 0.3);
  //       // dummyAggregate.body.setGravityFactor(1.2);
  //       // }
  //     } else {
  //       // reset when not sliding
  //       // dummyAggregate.body.setParam("friction", 1.0);
  //       // dummyAggregate.body.setGravityFactor(1.0);
  //     }
  //   });
  // // }, 20000);

  return {
    character: dummyPhysicsRoot,
    dummyAggregate: dummyAggregate,
  };

  // return {dummyPhysicsRoot, dummyAggregate};

  // character.physicsImpostor.registerOnPhysicsCollide(ground.physicsImpostor, function(main, collided) {
  //     characterCanJump = true; // Enable jumping again when touching the ground
  // });
}

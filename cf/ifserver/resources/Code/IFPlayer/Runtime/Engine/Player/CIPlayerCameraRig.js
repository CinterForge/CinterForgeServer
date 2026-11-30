/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer RPG player/camera spatial contract: CIPlayerCameraRig
 *
 * This is the ONE place that converts the RPG player's physical carrier and
 * rendered humanoid into first- and third-person camera placement.  Character
 * models are not allowed to dictate camera distances through assumed origins,
 * units, pivots, or rig conventions: the rendered humanoid's current WORLD
 * bounds are measured and used to derive feet, eye and torso positions.
 *
 * CIPlayerMovement owns locomotion and calls Update once per frame.
 * CIFPlayerInput owns mouse/keyboard look state.  OWB camera.js creates the
 * ArcRotateCamera but does not follow the player.  Do not add competing camera
 * writes elsewhere.
 */
class CIPlayerCameraRig {
    static PlayerWorldPosition(context) {
        const n=context?.dummyAggregate?.transformNode;
        return n?.getAbsolutePosition?.() || n?.position || context?.character?.getAbsolutePosition?.() || context?.character?.position || null;
    }

    // Measure only Abe's imported render meshes.  The transparent physics
    // capsule is intentionally excluded: its 22-unit historical dimensions are
    // a collision contract, not a statement about a replacement model's eyes.
    static PlayerVisualBounds(context, BABYLON) {
        let minX=Infinity,minY=Infinity,minZ=Infinity,maxX=-Infinity,maxY=-Infinity,maxZ=-Infinity;
        const seen=new Set();
        for(const node of context?.playerVisualNodes||[]){
            if (!node || seen.has(node) || node===context?.character) {
                continue;
            }
            seen.add(node);
            try{
                if (typeof node.getBoundingInfo!=='function') {
                    continue;
                }
                node.computeWorldMatrix?.(true);
                const b=node.getBoundingInfo()?.boundingBox;
                if (!b) {
                    continue;
                }
                minX=Math.min(minX,b.minimumWorld.x);
                    minY=Math.min(minY,b.minimumWorld.y);
                    minZ=Math.min(minZ,b.minimumWorld.z);
                maxX=Math.max(maxX,b.maximumWorld.x);
                    maxY=Math.max(maxY,b.maximumWorld.y);
                    maxZ=Math.max(maxZ,b.maximumWorld.z);
            } catch (_) {
            }
        }
        if (!Number.isFinite(minY) || maxY<=minY) {
            return null;
        }
        const height=maxY-minY;
        return {minX,minY,minZ,maxX,maxY,maxZ,height,center:new BABYLON.Vector3((minX+maxX)/2,(minY+maxY)/2,(minZ+maxZ)/2)};
    }

    static SpatialFrame(context,BABYLON){
        const carrier=this.PlayerWorldPosition(context);
        const bounds=this.PlayerVisualBounds(context,BABYLON);
        if(bounds){
            const x=bounds.center.x,z=bounds.center.z,h=bounds.height;
            return {carrier,bounds,height:h,eye:new BABYLON.Vector3(x,bounds.minY+h*.90,z),torso:new BABYLON.Vector3(x,bounds.minY+h*.62,z)};
        }
        if (!carrier) {
            return null;
        }
        // Fail visibly but remain usable if a model has not produced bounds yet.
        return {carrier,bounds:null,height:20,eye:new BABYLON.Vector3(carrier.x,carrier.y+9,carrier.z),torso:new BABYLON.Vector3(carrier.x,carrier.y+3,carrier.z)};
    }

    static Update(context,inputState){
        const B=window.CINTERFORGE_RPG_BABYLON;
        if (!context||!inputState||!B||!context.sourceCamera) {
            return;
        }
        const first=inputState.firstPerson===true;
        if (first) {
            this.UpdateFirstPerson(context,inputState,B);
        }
            else{this.RestoreThirdPersonConstraints(context);
            this.UpdateThirdPerson(context,inputState,B);
            }
        this.TracePerspectiveTransition(context,inputState,first,B);
    }

    static SaveThirdPersonCameraState(c){if(window.CINTERFORGE_RPG_SOURCE_CAMERA_STATE)return;
        window.CINTERFORGE_RPG_SOURCE_CAMERA_STATE={lowerBetaLimit:Number(c.lowerBetaLimit),upperBetaLimit:Number(c.upperBetaLimit),lowerRadiusLimit:Number(c.lowerRadiusLimit),upperRadiusLimit:Number(c.upperRadiusLimit),minZ:Number(c.minZ)};
        }
    static UpdateFirstPerson(context,input,B){
        const c=context.sourceCamera;
            this.SaveThirdPersonCameraState(c);
            c.lowerBetaLimit=.03;
            c.upperBetaLimit=Math.PI-.03;
            c.lowerRadiusLimit=.01;
            c.upperRadiusLimit=100000;
            c.minZ=.05;
        const f=this.SpatialFrame(context,B);
        if (!f) {
            return;
        }
        const eye=f.eye.clone();
        if (!input.flying&&input.sneak) {
            eye.y-=Math.min(f.height*.12,.75);
        }
        const yaw=Number(input.lookYaw)||0,pitch=Number(input.lookPitch)||0,cp=Math.cos(pitch);
        const look=new B.Vector3(Math.sin(yaw)*cp,Math.sin(pitch),Math.cos(yaw)*cp);
        // The eye anchor is anatomically inside the skull. A real first-person camera
        // must sit just in front of the face or the near plane sees Abe's head interior.
        // Scale the clearance from the measured humanoid height so replacement models
        // do not inherit a magic distance from the original OWB demo character.
        // First person renders Abe's world body invisible (CIPlayerMovement), so the
        // camera can live at the true eye anchor without fighting skull geometry.
        // Combat uses a dedicated camera-space sword viewmodel.
        const cameraPosition=eye;
        c.setTarget?.(cameraPosition.add(look));
            if (c.setPosition) {
                c.setPosition(cameraPosition);
            }
            else c.position?.copyFrom?.(cameraPosition);
            c.getViewMatrix?.(true);
            c.getScene().activeCamera=c;
    }

    static RestoreThirdPersonConstraints(context){
        const c=context.sourceCamera,s=window.CINTERFORGE_RPG_SOURCE_CAMERA_STATE;
        if (!s) {
            return;
        }
        if (Number.isFinite(s.lowerBetaLimit)) {
            c.lowerBetaLimit=s.lowerBetaLimit;
        }
            if (Number.isFinite(s.upperBetaLimit)) {
                c.upperBetaLimit=s.upperBetaLimit;
            }
            if (Number.isFinite(s.lowerRadiusLimit)) {
                c.lowerRadiusLimit=s.lowerRadiusLimit;
            }
            if (Number.isFinite(s.upperRadiusLimit)) {
                c.upperRadiusLimit=s.upperRadiusLimit;
            }
            if (Number.isFinite(s.minZ)) {
                c.minZ=s.minZ;
            }
        window.CINTERFORGE_RPG_SOURCE_CAMERA_STATE=null;
    }

    static UpdateThirdPerson(context,input,B){
        const c=context.sourceCamera,f=this.SpatialFrame(context,B);
        if (!f) {
            return;
        }
        // GAMEPLAY LOOK-PITCH CONTRACT
        // ----------------------------
        // The OWB/Build ArcRotateCamera may arrive with an upperBetaLimit at the
        // horizon (PI/2). That is appropriate for an editor orbit camera, but it
        // prevents the gameplay chase camera from following a player's upward
        // look direction -- most obvious while flying. Gameplay owns its pitch
        // range, so allow the chase camera to orbit just short of both vertical
        // poles. CIFPlayerInput independently clamps lookPitch to +/-1.52 rad.
        c.lowerBetaLimit=.03;
        c.upperBetaLimit=Math.PI-.03;
        // THIRD-PERSON DISTANCE CONTRACT
        // ------------------------------
        // IFPlayer uses a fixed chase distance.  ArcRotateCamera.setPosition(),
        // first-person mode, mouse-wheel zoom, and collision/constraint updates can
        // all mutate `radius`; allowing that value to leak back into third person
        // made Abe surge toward/away from the viewer and was disorienting.  Derive
        // the preferred high framing once from the normalized humanoid height (5x height) and
        // then enforce it every third-person frame.
        if(!Number.isFinite(Number(context.thirdPersonFixedRadius)))
            context.thirdPersonFixedRadius=Math.max(f.height*5.0,10);
        const fixedRadius=Number(context.thirdPersonFixedRadius);
        c.lowerRadiusLimit=fixedRadius;
        c.upperRadiusLimit=fixedRadius;
        c.radius=fixedRadius;
        context.thirdPersonFramingInitialized=true;
        c.setTarget?.(f.torso);
        if(input.lookInitialized===true){
            const yaw=Number(input.lookYaw)||0,pitch=Number(input.lookPitch)||0;
            c.alpha=Math.PI*1.5-yaw;
            const lo=Number.isFinite(Number(c.lowerBetaLimit))?Number(c.lowerBetaLimit):.03;
            const hi=Number.isFinite(Number(c.upperBetaLimit))?Number(c.upperBetaLimit):Math.PI/2;
            // Third person follows the player's authored look direction at a
            // normal chase angle. Do NOT raise the camera above the tallest world
            // mesh: that turned every large scene into an unintended aerial/map
            // view and hid the authored spawn-facing relationship.
            const levelChaseBeta=Math.PI/2;
            c.beta=Math.max(lo,Math.min(hi,levelChaseBeta+pitch));
        }
        c.getViewMatrix?.(true);
        c.getScene().activeCamera=c;
    }

    static TracePerspectiveTransition(context,input,first,B){
        if (context.lastFirstPerson===first) {
            return;
        }
            context.lastFirstPerson=first;
            try{const f=this.SpatialFrame(context,B),c=context.sourceCamera,t=c.getTarget?.();
            globalThis.CINTERFORGE_RPG_TRACE?.('info',first?'RPG first-person camera entered':'RPG third-person camera restored',{carrier:f?.carrier?{x:f.carrier.x,y:f.carrier.y,z:f.carrier.z}:null,visualBounds:f?.bounds?{minY:f.bounds.minY,maxY:f.bounds.maxY,height:f.bounds.height}:null,eye:f?.eye?{x:f.eye.x,y:f.eye.y,z:f.eye.z}:null,torso:f?.torso?{x:f.torso.x,y:f.torso.y,z:f.torso.z}:null,cameraPosition:c.position?{x:c.position.x,y:c.position.y,z:c.position.z}:null,cameraTarget:t?{x:t.x,y:t.y,z:t.z}:null,cameraRadius:Number(c.radius),pointerLocked:!!input.pointerLocked});
            } catch (_) {
            }
    }
}
window.CIPlayerCameraRig=CIPlayerCameraRig;

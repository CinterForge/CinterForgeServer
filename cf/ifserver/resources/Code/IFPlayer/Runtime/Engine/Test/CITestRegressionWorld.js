/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer presentation controller: CITestRegressionWorld
 *
 * Purpose: implements one focused browser-side IFPlayer presentation/runtime concern.
 * Ownership boundary: IFPlayer presentation coordinates UI and runtime services; the
 * Open World Builder remains a supplied RPG/gameplay subsystem and CIFPlayerInput
 * remains the sole owner of physical browser input.
 *
 * Maintenance rule: preserve current behavior while refactoring. Prefer descriptive
 * CIFPlayer/CIPlayer class names, explicit ownership, and compatibility shims over
 * broad globals or duplicated application state.
 */

//========= Copyright 2025+, CinterForge, Inc. All rights reserved. ============
//
// CITestRegressionWorld
// ---------------------------------------------------------------------------
// Source-controlled, deterministic Build-mode RPG regression environment.
// CIFPlayerInput remains the sole browser input owner. This world only consumes
// semantic action serials from CINTERFORGE_RPG_INPUT_STATE; it never installs
// keyboard, mouse, pointer-lock, or controller listeners of its own.
//=============================================================================
class CITestWorldSpaceAdapter {
    constructor({BABYLON, scene, authoredToWorldMatrix, authoredBaseY = 0, surfacePredicate = null}) {
        if (!BABYLON || !scene || !authoredToWorldMatrix) {
            throw new Error('[ifplayer-rpg] WorldSpaceAdapter requires Babylon, scene, and authored-to-world matrix');
        }
        this.BABYLON = BABYLON;
        this.scene = scene;
        this.authoredToWorldMatrix = authoredToWorldMatrix.clone();
        this.worldToAuthoredMatrix = authoredToWorldMatrix.clone();
        this.worldToAuthoredMatrix.invert();
        this.authoredBaseY = Number(authoredBaseY) || 0;
        this.surfacePredicate = surfacePredicate || (mesh => !!mesh?.metadata?.regressionCollidable);

        const unitX = BABYLON.Vector3.TransformNormal(BABYLON.Axis.X, this.authoredToWorldMatrix).length();
        const unitY = BABYLON.Vector3.TransformNormal(BABYLON.Axis.Y, this.authoredToWorldMatrix).length();
        const unitZ = BABYLON.Vector3.TransformNormal(BABYLON.Axis.Z, this.authoredToWorldMatrix).length();
        const maximumUnit = Math.max(unitX, unitY, unitZ);
        const minimumUnit = Math.min(unitX, unitY, unitZ);
        if (!Number.isFinite(maximumUnit) || minimumUnit <= 0) {
            throw new Error('[ifplayer-rpg] WorldSpaceAdapter has an invalid authored-to-world scale');
        }
        if (Math.abs(maximumUnit - minimumUnit) > maximumUnit * 1e-5) {
            throw new Error('[ifplayer-rpg] WorldSpaceAdapter requires uniform physical scale; stretch layout separately');
        }
        this.uniformScale = (unitX + unitY + unitZ) / 3;
        if (Math.abs(this.uniformScale - 1) > 1e-5) {
            throw new Error(`[ifplayer-rpg] WorldSpaceAdapter requires fixed-scale Testing Grounds; resolved scale=${this.uniformScale}`);
        }
        this.baseWorldY = this.authoredPointToWorld(0, this.authoredBaseY, 0).y;
    }

    authoredPointToWorld(x, y, z) {
        return this.BABYLON.Vector3.TransformCoordinates(
            new this.BABYLON.Vector3(Number(x) || 0, Number(y) || 0, Number(z) || 0),
            this.authoredToWorldMatrix
        );
    }

    worldPointToAuthored(point) {
        return this.BABYLON.Vector3.TransformCoordinates(point, this.worldToAuthoredMatrix);
    }

    authoredDirectionToWorld(x, y, z) {
        const direction = this.BABYLON.Vector3.TransformNormal(
            new this.BABYLON.Vector3(Number(x) || 0, Number(y) || 0, Number(z) || 0),
            this.authoredToWorldMatrix
        );
        if (direction.lengthSquared() > 1e-10) direction.normalize();
        return direction;
    }

    authoredDistanceToWorld(distance) {
        return (Number(distance) || 0) * this.uniformScale;
    }

    authoredSizeToWorld(x, y, z) {
        return new this.BABYLON.Vector3(
            this.authoredDistanceToWorld(x),
            this.authoredDistanceToWorld(y),
            this.authoredDistanceToWorld(z)
        );
    }

    authoredYawToWorld(yaw) {
        const forward = this.authoredDirectionToWorld(Math.sin(Number(yaw) || 0), 0, Math.cos(Number(yaw) || 0));
        return Math.atan2(forward.x, forward.z);
    }

    surfaceYAt(worldX, worldZ, {fromY = null, maxDistance = null} = {}) {
        const startY = Number.isFinite(Number(fromY)) ? Number(fromY) : this.baseWorldY + this.authoredDistanceToWorld(256);
        const distance = Number.isFinite(Number(maxDistance)) ? Number(maxDistance) : this.authoredDistanceToWorld(512);
        const ray = new this.BABYLON.Ray(
            new this.BABYLON.Vector3(Number(worldX) || 0, startY, Number(worldZ) || 0),
            this.BABYLON.Axis.Y.scale(-1),
            distance
        );
        const hit = this.scene.pickWithRay(ray, this.surfacePredicate, false);
        return hit?.hit && hit?.pickedPoint ? Number(hit.pickedPoint.y) : this.baseWorldY;
    }

    placeBottomOnSurface(node, worldX, worldZ, elevation = 0) {
        if (!node) return null;
        node.computeWorldMatrix?.(true);
        const meshes = [node, ...(node.getChildMeshes?.(false) || [])].filter(mesh => mesh?.getBoundingInfo?.());
        let minimumY = Number.POSITIVE_INFINITY;
        for (const mesh of meshes) {
            mesh.computeWorldMatrix?.(true);
            minimumY = Math.min(minimumY, mesh.getBoundingInfo().boundingBox.minimumWorld.y);
        }
        const surfaceY = this.surfaceYAt(worldX, worldZ) + Number(elevation || 0);
        if (Number.isFinite(minimumY)) node.position.y += surfaceY - minimumY;
        node.computeWorldMatrix?.(true);
        return surfaceY;
    }

    placeBottomAtWorldY(node, worldY) {
        if (!node) return null;
        node.computeWorldMatrix?.(true);
        const meshes = [node, ...(node.getChildMeshes?.(false) || [])].filter(mesh => mesh?.getBoundingInfo?.());
        let minimumY = Number.POSITIVE_INFINITY;
        for (const mesh of meshes) {
            mesh.computeWorldMatrix?.(true);
            minimumY = Math.min(minimumY, mesh.getBoundingInfo().boundingBox.minimumWorld.y);
        }
        const targetWorldY = Number(worldY);
        if (Number.isFinite(minimumY) && Number.isFinite(targetWorldY)) {
            node.position.y += targetWorldY - minimumY;
        }
        node.computeWorldMatrix?.(true);
        return targetWorldY;
    }

    insetXZBounds(bounds, halfWidth, halfDepth, clearance = 0) {
        const insetX = Math.max(0, Number(halfWidth) || 0) + Math.max(0, Number(clearance) || 0);
        const insetZ = Math.max(0, Number(halfDepth) || 0) + Math.max(0, Number(clearance) || 0);
        const result = {
            minX: Number(bounds.minX) + insetX,
            maxX: Number(bounds.maxX) - insetX,
            minZ: Number(bounds.minZ) + insetZ,
            maxZ: Number(bounds.maxZ) - insetZ
        };
        if (result.minX >= result.maxX || result.minZ >= result.maxZ) {
            throw new Error('[ifplayer-rpg] WorldSpaceAdapter inset leaves no usable X/Z area');
        }
        return result;
    }
}

class CITestRegressionWorld {
    static current = null;

    static Spec() {
        return {
            id:'cinterforge-rpg-regression-v1',
            blockSize:1,
            baseY:0,
            halfExtentBlocks:24,
            outerWallHeightBlocks:2,
            zones:['spawn-yard','pickup-lane','jump-course','slope-course','dracula-test-house','tree-obstacles','ladder-tower','breakable-yard','npc-editor-station','current-strip','hazard-strip'],
            pickupKinds:['key','torch','book','apple','gem'],
            houseRooms:['foyer','main-hall','study','bedroom','upper-landing','cellar']
        };
    }

    static installPromise = null;
    static installScene = null;

    static async Install(options = {}) {
        const scene = options?.scene || null;
        if (this.current?.scene === scene) {
            return this.current;
        }
        if (this.installPromise) {
            if (this.installScene !== scene) {
                throw new Error('[ifplayer-rpg] Testing Grounds install already owns a different live scene');
            }
            window.CIFPlayerRPG?.Log?.('info', 'Testing Grounds joining in-flight install', {
                sceneMeshes: scene?.meshes?.length || 0
            });
            return await this.installPromise;
        }

        this.installScene = scene;
        this.installPromise = this._InstallUnlocked(options);
        try {
            return await this.installPromise;
        } finally {
            this.installPromise = null;
            this.installScene = null;
        }
    }

    static async _InstallUnlocked({scene,manager,additive=false,managePlayerPhysics=true}={}) {
        const trace=(level,message,detail=null)=>window.CIFPlayerRPG?.Log?.(level,message,detail);
        if (!scene) {
            throw new Error('[ifplayer-rpg] regression world requires an active scene');
        }
        trace?.('info','Testing Grounds runtime install begin',{sceneMeshes:scene.meshes?.length||0,activeCamera:String(scene.activeCamera?.name||''),managerReady:!!manager});
        if (this.current?.scene===scene) {
            return this.current;
        }
        this.current?.Dispose?.();
        const BABYLON=window.CINTERFORGE_RPG_BABYLON;
        if (!BABYLON) {
            throw new Error('[ifplayer-rpg] regression world requires shared Babylon 9.26.1 runtime');
        }
        const spec=this.Spec(), B=spec.blockSize, baseY=spec.baseY;

        // Build mode uses OpenRPG's builder only as a runtime/player bootstrap.
        // The stock island itself is not part of the CinterForge regression
        // environment. Remove its render/physics world before constructing the
        // source-controlled test world. Preserve only the live player hierarchy,
        // camera/runtime helpers, and CinterForge's own movement/viewmodel nodes.
        const movement=window.CINTERFORGE_RPG_MOVEMENT_CONTEXT;
        if(!movement?.dummyAggregate?.transformNode || !movement?.dummyAggregate?.body)
            throw new Error('[ifplayer-rpg] regression world requires the unified movement/player context before replacing the Build test world');
        const preserve=[
            movement?.character, movement?.hero, movement?.dummyAggregate?.transformNode,
            movement?.sourceCamera, movement?.firstPersonCamera
        ].filter(Boolean);
        const related=(node,target)=>{
            if (!node||!target) {
                return false;
            }
            if (node===target) {
                return true;
            }
            let p=node.parent;
             while(p){ if(p===target) return true;
             p=p.parent;
             }
            p=target.parent;
             while(p){ if(p===node) return true;
             p=p.parent;
             }
            return false;
        };
        const keepNode=node=>{
            if (!node) {
                return false;
            }
            if (String(node.name||'').startsWith('cinterforge-rpg-')) {
                return true;
            }
            return preserve.some(target=>related(node,target));
        };
        // In the one-live-world editor architecture Testing Grounds is an additive
        // gameplay fixture layer. It must never interpret the already-realized
        // CIFWorld/Map meshes as OWB stock and delete them. Legacy Build/Play may
        // still request replacement semantics explicitly by leaving additive false.
        const stockMeshes=additive ? [] : (scene.meshes||[]).filter(mesh=>!keepNode(mesh));
        const stockSet=new Set(stockMeshes);
        if (!additive) {
            try{
                const bodies=scene.getPhysicsEngine?.()?.getBodies?.() || [];
                for(const body of [...bodies]){
                    const node=body?.transformNode || body?._transformNode || null;
                    if(node && !keepNode(node)){ try{body.dispose?.();
                    } catch (_) {
                        }
                    }
                }
            } catch (_) {
            }
            for(const mesh of stockMeshes){
                try{mesh.physicsBody?.dispose?.();
                } catch (_) {
                }
                try{mesh.physicsImpostor?.dispose?.();
                } catch (_) {
                }
                try{mesh.dispose(false,true);
                }catch(_){ try{mesh.setEnabled?.(false);
                } catch (__) {
                    }
                }
            }
        }
        window.CINTERFORGE_RPG_STOCK_BUILD_WORLD_REMOVED={meshCount:stockMeshes.length};
        trace?.('info', additive ? 'Testing Grounds additive install retained live CIFWorld' : 'Testing Grounds stock cleanup complete', {
            removedMeshCount:stockMeshes.length,
            remainingMeshCount:scene.meshes?.length||0,
            additive:additive===true
        });

        // The structural root carries only the Testing Grounds world anchor. Runtime
        // fixtures are converted to final world coordinates once and therefore live
        // under an identity root. Neither root is allowed to rescale the loaded world
        // or introduce a second placement transform.
        const root=new BABYLON.TransformNode('cinterforge-regression-world',scene);
        const runtimeFixtureRoot=new BABYLON.TransformNode('cinterforge-regression-runtime-fixtures',scene);
        const physics=[], pickups=[], doors=[], placedBlocks=[], combatTargets=[], environmentZones=[];
        const materials=new Map();

        // regression_world.gltf is authored in glTF/right-handed source space,
        // while Babylon runs the RPG scene in its left-handed world space. The
        // glTF loader owns that conversion at its __root__ node. Keep one explicit
        // source->world contract for *all* authored regression content so runtime
        // fixtures (doors, ladder volume, pickups, signs, zones, spawn, etc.) stay
        // aligned with the imported architecture after transform-preserving reparent.
        let sourceToWorldMatrix=BABYLON.Matrix.Identity();
        let worldSpaceAdapter=null;
        const sourcePoint=(x,y,z)=>{
            if (!worldSpaceAdapter) throw new Error('[ifplayer-rpg] WorldSpaceAdapter used before Testing Grounds source transform was resolved');
            return worldSpaceAdapter.authoredPointToWorld(x,y,z);
        };
        const sourceVector=(x,y,z)=>{
            if (!worldSpaceAdapter) throw new Error('[ifplayer-rpg] WorldSpaceAdapter used before Testing Grounds source transform was resolved');
            return worldSpaceAdapter.authoredDirectionToWorld(x,y,z);
        };
        const sourceYawToWorld=yaw=>{
            if (!worldSpaceAdapter) throw new Error('[ifplayer-rpg] WorldSpaceAdapter used before Testing Grounds source transform was resolved');
            return worldSpaceAdapter.authoredYawToWorld(yaw);
        };

        const blockTexture=(name,palette,pattern='noise')=>{
            const texture=new BABYLON.DynamicTexture(`regression-texture-${name}`,{width:16,height:16},scene,false);
            const ctx=texture.getContext();
            const seed=[...String(name)].reduce((n,ch)=>(n*33+ch.charCodeAt(0))>>>0,2166136261);
            const color=(rgb)=>`rgb(${rgb[0]},${rgb[1]},${rgb[2]})`;
            for(let y=0;y<16;y++){
                for(let x=0;x<16;x++){
                    let index=(Math.imul(seed^(x*374761393)^(y*668265263),1274126177)>>>28)%palette.length;
                    if (pattern==='planks') {
                        index=((Math.floor(y/4)+(x===0?1:0))%palette.length);
                    }
                    else if(pattern==='log') index=((Math.floor(x/3)+(y%5===0?1:0))%palette.length);
                    else if(pattern==='bedrock') index=((Math.floor(x/2)+Math.floor(y/3)+(index&1))%palette.length);
                    else if(pattern==='leaves') index=((x+y+index)%palette.length);
                    ctx.fillStyle=color(palette[index]);
                    ctx.fillRect(x,y,1,1);
                }
            }
            texture.update(false);
            texture.wrapU=BABYLON.Texture?.WRAP_ADDRESSMODE??1;
            texture.wrapV=BABYLON.Texture?.WRAP_ADDRESSMODE??1;
            texture.updateSamplingMode?.(BABYLON.Texture?.NEAREST_SAMPLINGMODE??1);
            return texture;
        };
        const texturePalettes={
            grass:{palette:[[82,122,72],[91,137,79],[70,104,62],[103,145,87]],pattern:'noise'},
            bedrock:{palette:[[44,45,48],[68,69,72],[32,33,36],[86,87,90]],pattern:'bedrock'},
            stone:{palette:[[93,95,97],[111,113,115],[76,78,81],[126,127,128]],pattern:'noise'},
            wood:{palette:[[111,67,31],[132,82,38],[93,53,24],[147,94,46]],pattern:'planks'},
            plaster:{palette:[[86,88,91],[101,103,106],[72,74,77],[116,117,119]],pattern:'stone'},
            stair:{palette:[[111,67,31],[132,82,38],[93,53,24],[147,94,46]],pattern:'planks'},
            ramp:{palette:[[93,95,97],[111,113,115],[76,78,81],[126,127,128]],pattern:'noise'},
            tree:{palette:[[82,49,25],[101,61,30],[68,39,20],[120,72,34]],pattern:'log'},
            leaves:{palette:[[45,92,48],[56,108,57],[37,76,41],[66,118,64]],pattern:'leaves'}
        };
        const material=(name,color,{emissive=false,textureKey=null}={})=>{
            if (materials.has(name)) {
                return materials.get(name);
            }
            const m=new BABYLON.StandardMaterial(`regression-${name}`,scene);
            m.diffuseColor=new BABYLON.Color3(...color);
            const textureSpec=textureKey?texturePalettes[textureKey]:null;
            if(textureSpec){
                m.diffuseTexture=blockTexture(textureKey,textureSpec.palette,textureSpec.pattern);
                m.diffuseColor=new BABYLON.Color3(1,1,1);
            }
            // Diffuse/color-map only: no normal, bump, metallic, roughness, or
            // specular maps. Keep the regression world matte and block-readable.
            m.specularColor=new BABYLON.Color3(0,0,0);
            m.specularPower=1;
            if (emissive) {
                m.emissiveColor=m.diffuseColor.scale(.12);
            }
            materials.set(name,m);
             return m;
        };
        const mats={
            grass:material('grass',[1,1,1],{textureKey:'grass'}), bedrock:material('bedrock',[1,1,1],{textureKey:'bedrock'}), stone:material('stone',[1,1,1],{textureKey:'stone'}),
            wood:material('wood',[1,1,1],{textureKey:'wood'}), plaster:material('plaster',[1,1,1],{textureKey:'plaster'}), stair:material('stair',[1,1,1],{textureKey:'stair'}),
            ramp:material('ramp',[1,1,1],{textureKey:'ramp'}), tree:material('tree',[1,1,1],{textureKey:'tree'}), leaves:material('leaves',[1,1,1],{textureKey:'leaves'}),
            key:material('pickup-key',[.58,.49,.22],{emissive:true}), torch:material('pickup-torch',[.66,.34,.17],{emissive:true}),
            book:material('pickup-book',[.30,.11,.11],{emissive:true}), apple:material('pickup-apple',[.46,.12,.10],{emissive:true}),
            gem:material('pickup-gem',[.18,.43,.55],{emissive:true}), marker:material('marker',[.43,.43,.20],{emissive:true}), water:material('water-current',[.08,.32,.58],{emissive:true}), lava:material('lava-hazard',[.72,.18,.04],{emissive:true})
        };
        const aggregate=(mesh,{mass=0,friction=.92,restitution=0}={})=>{
            try{
                if (!BABYLON.PhysicsAggregate||!BABYLON.PhysicsShapeType) {
                    return null;
                }
                const a=new BABYLON.PhysicsAggregate(mesh,BABYLON.PhysicsShapeType.BOX,{mass,friction,restitution},scene);
                // Mark only meshes that really own a physics aggregate. Movement's
                // ground probe uses this bit so decorative signs, pickup visuals,
                // water/hazard overlays, and other non-colliding geometry can never
                // masquerade as floor support.
                mesh.metadata={...(mesh.metadata||{}),regressionCollidable:true};
                physics.push(a);
                 return a;
            }catch(error){ trace?.('warn','Regression physics aggregate failed',{mesh:String(mesh?.name||''),error:String(error?.stack||error?.message||error)});
                return null;
                }
        };
        const tiledFaceUV=size=>{
            const widthTiles=Math.max(1,Math.abs(Number(size?.[0])||B)/B);
            const heightTiles=Math.max(1,Math.abs(Number(size?.[1])||B)/B);
            const depthTiles=Math.max(1,Math.abs(Number(size?.[2])||B)/B);
            const uv=(u,v)=>new BABYLON.Vector4(0,0,u,v);
            // Babylon box face order: front, back, right, left, top, bottom.
            // Give every face approximately one 16x16 texture tile per regression
            // block in world space rather than stretching a single tile over the
            // entire ground, wall, stair, or ramp mesh.
            return [
                uv(widthTiles,heightTiles),uv(widthTiles,heightTiles),
                uv(depthTiles,heightTiles),uv(depthTiles,heightTiles),
                uv(widthTiles,depthTiles),uv(widthTiles,depthTiles)
            ];
        };
        const box=(name,pos,size,mat,{rotation=null,collide=true}={})=>{
            const mesh=BABYLON.MeshBuilder.CreateBox(name,{width:size[0]*worldSpaceAdapter.uniformScale,height:size[1]*worldSpaceAdapter.uniformScale,depth:size[2]*worldSpaceAdapter.uniformScale,faceUV:tiledFaceUV(size),wrap:true},scene);
            const worldPos=sourcePoint(...pos);
            mesh.parent=runtimeFixtureRoot;
             mesh.position.copyFrom(worldPos);
            if (rotation) {
                mesh.rotation.copyFromFloats(rotation[0]||0,sourceYawToWorld(rotation[1]||0),rotation[2]||0);
            }
            mesh.material=mat;
             mesh.isPickable=true;
             mesh.metadata={...(mesh.metadata||{}),regression:true};
            if (collide) {
                aggregate(mesh);
            }
             return mesh;
        };
        const cylinder=(name,pos,height,diameter,mat,{collide=true}={})=>{
            const mesh=BABYLON.MeshBuilder.CreateCylinder(name,{height:height*worldSpaceAdapter.uniformScale,diameter:diameter*worldSpaceAdapter.uniformScale,tessellation:12},scene);
            const worldPos=sourcePoint(...pos);
            mesh.parent=runtimeFixtureRoot;
                mesh.position.copyFrom(worldPos);
                mesh.material=mat;
                mesh.isPickable=true;
                mesh.metadata={regression:true};
            if (collide) {
                aggregate(mesh);
            }
             return mesh;
        };
        const sign=(name,pos,text)=>{ const m=box(`marker-${name}`,pos,[B*.18,B*.18,B*.18],mats.marker,{collide:false});
            m.metadata.regressionLabel=text;
            return m;
            };

        // Local Test is part of the local authoring loop. The Testing Grounds master
        // and every replacement representation therefore come from local canonical
        // state. Cloudflare is only involved through explicit Push/Pull/Prune.
        const testingGroundsPath='TestingGrounds/testing_grounds.gltf';
        if (!window.CIFRuntime?.stagedAssetUrl || !window.CIFRuntime?.assetCommand) {
            throw new Error('[ifplayer-rpg] Local Test asset services are unavailable');
        }
        const structureUrl=await CIFRuntime.stagedAssetUrl('testing-grounds-gltf',{path:testingGroundsPath});
        trace?.('info','Testing Grounds local master load start',{url:structureUrl});
        const preexistingMeshes=new Set(scene.meshes||[]);
        if (!window.CIFGltf21ExternalAssets?.LoadSceneAsync) {
            throw new Error('[ifplayer-rpg] glTF 2.1 External Assets compatibility loader is not loaded');
        }
        const localAssetURLPromises=new Map();
        const imported=await window.CIFGltf21ExternalAssets.LoadSceneAsync(structureUrl,scene,{
            // Testing Grounds is loaded once during project bootstrap into the shared
            // CIFWorld. Its authored master owns placement/collision, while its UCI
            // replacements own the visible presentation. Both belong to the explicit
            // Test-only hierarchy; Map/Test switching only changes that hierarchy's
            // enabled presentation and never reloads either layer.
            loadExternalReplacements: true,
            resolveReplacementURL: async ({replacement,node,nodeIndex}) => {
                const uci=String(replacement?.uci||'').trim();
                if (!uci) {
                    throw new Error(`[ifplayer-rpg] Testing Grounds replacement has no UCI: ${String(replacement?.name||node?.name||nodeIndex)}`);
                }

                let modelURLPromise=localAssetURLPromises.get(uci);
                if (!modelURLPromise) {
                    modelURLPromise=(async()=>{
                        // Testing Grounds replacements are ordinary UCI 3D assets.
                        // Blockify is a Terrain representation and must never be a
                        // prerequisite for RPG regression fixtures.
                        const resolved=await CIFRuntime.assetCommand({operation:'local-asset-resolve',uci});
                        const modelPath=String(resolved?.block_model||'').trim();
                        if (!modelPath) {
                            throw new Error(`[ifplayer-rpg] Testing Grounds UCI has no canonical Blockify representation: ${uci}`);
                        }
                        const modelUrl=await CIFRuntime.stagedAssetUrl('saved-file',{path:modelPath});
                        trace?.('info','Testing Grounds canonical Blockify resolved',{uci,modelPath});
                        return modelUrl;
                    })();
                    localAssetURLPromises.set(uci,modelURLPromise);
                }
                return await modelURLPromise;
            }
        });
        trace?.('info','Testing Grounds UCI instance cache ready', {
            uniqueAssets: localAssetURLPromises.size,
            externalReplacements: true
        });
        const loaderRoot=(imported.meshes||[]).find(mesh=>String(mesh?.name||'')==='__root__');
        if (!loaderRoot) {
            throw new Error('[ifplayer-rpg] TestingGrounds/testing_grounds.gltf loader root is missing; source/world coordinate conversion is undefined');
        }

        // TESTING GROUNDS -> WORLD ANCHOR CONTRACT
        // -----------------------------------------
        // Testing Grounds is a fixed-scale prefab. The loaded CIFWorld is never
        // moved or rescaled. In additive Test mode, attach the Testing Grounds
        // ground edge directly to the loaded World's authored platform/terrain edge.
        // This changes only the Testing Grounds root; camera/player state is untouched.
        root.parent=null;
        root.position.copyFromFloats(0,0,0);
        root.rotationQuaternion=BABYLON.Quaternion.Identity();
        root.scaling.copyFromFloats(1,1,1);
        loaderRoot.parent=root;
        root.computeWorldMatrix?.(true);
        loaderRoot.computeWorldMatrix?.(true);

        const importedSceneMeshes=(scene.meshes||[]).filter(mesh=>mesh && !preexistingMeshes.has(mesh) && mesh!==loaderRoot && String(mesh.name||'')!=='__root__');
        const placementNameBeforeAnchor=mesh=>{
            let node=mesh;
            while(node){
                if(String(node?.name||'')==='regression-ground') return 'regression-ground';
                node=node.parent||null;
            }
            return '';
        };
        const authoredGroundProxy=importedSceneMeshes.find(mesh=>placementNameBeforeAnchor(mesh)==='regression-ground');
        if(!authoredGroundProxy){
            throw new Error('[ifplayer-rpg] Testing Grounds master has no regression-ground proxy for world-anchor attachment');
        }
        authoredGroundProxy.computeWorldMatrix?.(true);
        const sourceGroundBounds=authoredGroundProxy.getBoundingInfo?.()?.boundingBox;
        if(!sourceGroundBounds){
            throw new Error('[ifplayer-rpg] Testing Grounds regression-ground has no source bounds for world-anchor attachment');
        }
        const sourceGroundMinimum=sourceGroundBounds.minimumWorld.clone();
        const sourceGroundMaximum=sourceGroundBounds.maximumWorld.clone();
        const sourceGroundCenter=sourceGroundMinimum.add(sourceGroundMaximum).scale(.5);

        // The Testing Grounds attaches on the open/front (+Z) side of the World
        // Holo projector.  The central path terminates on the opposite (-Z) side;
        // using central_path_10 therefore attached loaded worlds behind the projector.
        // Resolve the projector itself and use its front ground-edge as the semantic
        // attachment point.  This is rigid placement only: no scale or camera change.
        // Resolve the named projector NODE first, then measure its complete hierarchy.
        // Using the first descendant mesh made the attachment depend on GLTF mesh
        // decomposition and could select only one piece of the projector.
        const importedSceneNodes=[...(imported.transformNodes||[]),...(imported.meshes||[])];
        const worldHoloProjectorNode=importedSceneNodes.find(node=>String(node?.name||'')==='world_holo_projector');
        if(!worldHoloProjectorNode){
            throw new Error('[ifplayer-rpg] Testing Grounds master has no world_holo_projector for front attachment');
        }
        worldHoloProjectorNode.computeWorldMatrix?.(true);
        const projectorMeshes=[worldHoloProjectorNode,...(worldHoloProjectorNode.getDescendants?.(false)||[])]
            .filter(node=>node?.getBoundingInfo?.()&&node?.getTotalVertices?.()>0);
        if(!projectorMeshes.length){
            throw new Error('[ifplayer-rpg] Testing Grounds Holo projector hierarchy has no authored mesh bounds');
        }
        let projectorMinimum=null;
        let projectorMaximum=null;
        for(const projectorMesh of projectorMeshes){
            projectorMesh.computeWorldMatrix?.(true);
            projectorMesh.refreshBoundingInfo?.();
            const projectorBounds=projectorMesh.getBoundingInfo().boundingBox;
            projectorMinimum=projectorMinimum
                ? BABYLON.Vector3.Minimize(projectorMinimum,projectorBounds.minimumWorld)
                : projectorBounds.minimumWorld.clone();
            projectorMaximum=projectorMaximum
                ? BABYLON.Vector3.Maximize(projectorMaximum,projectorBounds.maximumWorld)
                : projectorBounds.maximumWorld.clone();
        }
        // Loaded worlds sit one gameplay block in front of the Holo projector,
        // not through its front face.  Testing Grounds uses +Z as the projector's
        // authored front direction, and Spec().blockSize is the gameplay block unit.
        const holoFrontAttachmentPoint=new BABYLON.Vector3(
            (projectorMinimum.x+projectorMaximum.x)*.5,
            sourceGroundMaximum.y,
            projectorMaximum.z + B
        );

        const worldAnchorRotation=BABYLON.Quaternion.Identity();
        const worldAnchorPosition=new BABYLON.Vector3();
        let loadedWorldAttachmentAnchor=null;
        let loadedWorldGroundAnchor=null;
        let worldAnchorSource='';
        if(additive) {
            // Prefer the authored Floor named exactly "Ground".  During migration,
            // an older story may not have that name yet; Map then resolves the lowest
            // semantic floor as a temporary runtime Ground without renaming or saving it.
            // Once the author assigns Ground, that explicit name wins automatically.
            const mapRuntime=window.CIFMapRuntime;
            if(typeof mapRuntime?.groundFloorMeshes!=='function') {
                throw new Error('[ifplayer-rpg] Testing Grounds requires CIFMapRuntime.groundFloorMeshes');
            }
            // Map owns the semantic Floor collection. Do not rediscover Floors from
            // a scene-mesh timing snapshot: shared-world bootstrap can legitimately
            // create or reconcile Map presentation after that snapshot was taken.
            const groundFloorMeshes=mapRuntime.groundFloorMeshes()
                .filter(mesh=>mesh && !mesh.isDisposed?.() && mesh.getBoundingInfo?.());

            let groundFloorMesh=null;
            let groundBounds=null;
            let groundSource='semantic-floor';

            if(groundFloorMeshes.length===1) {
                groundFloorMesh=groundFloorMeshes[0];
                groundFloorMesh.computeWorldMatrix?.(true);
                groundBounds=groundFloorMesh.getBoundingInfo().boundingBox;
            } else if(groundFloorMeshes.length===0 && String(window.CINTERFORGE_IF_MODE||'').trim().toLowerCase()==='frobozz') {
                /*
                 * Frobozz's composite authored shell is Data/map/map.glb.  Unlike a
                 * generated single-story Map it contains authored room/connector nodes,
                 * not synthetic section_floor meshes.  Test still needs one stable
                 * source-ground anchor, so resolve the lowest authored Frobozz room.
                 * This uses the shell that is actually resident in Babylon; it does not
                 * invent or persist a fake Floor into Project Data.
                 */
                const frobozzRoomNodes=(scene.transformNodes||[])
                    .filter(node=>{
                        if(!node || node.isDisposed?.() || !node.getHierarchyBoundingVectors?.()) return false;
                        const name=String(node.name||'');
                        return name.startsWith('room:') && String(node.metadata?.type||'')==='room';
                    });
                const roomBounds=frobozzRoomNodes.map(node=>{
                    node.computeWorldMatrix?.(true);
                    return {node,bounds:node.getHierarchyBoundingVectors(true)};
                }).filter(entry=>entry.bounds?.min && entry.bounds?.max);
                roomBounds.sort((left,right)=>{
                    const leftCenter=(left.bounds.min.y+left.bounds.max.y)*0.5;
                    const rightCenter=(right.bounds.min.y+right.bounds.max.y)*0.5;
                    return leftCenter-rightCenter;
                });
                if(roomBounds.length===0) {
                    throw new Error('[ifplayer-rpg] Frobozz Testing Grounds could not resolve any authored room geometry from the resident composite map shell');
                }
                groundFloorMesh=roomBounds[0].node;
                groundBounds={
                    minimumWorld:roomBounds[0].bounds.min,
                    maximumWorld:roomBounds[0].bounds.max
                };
                groundSource='frobozz-lowest-authored-room';
            } else {
                throw new Error(`[ifplayer-rpg] Testing Grounds requires exactly one resolved World Ground floor; found ${groundFloorMeshes.length}`);
            }

            const groundMinimum=groundBounds.minimumWorld;
            const groundMaximum=groundBounds.maximumWorld;
            loadedWorldGroundAnchor=new BABYLON.Vector3(
                (groundMinimum.x+groundMaximum.x)*.5,
                groundMaximum.y,
                groundMinimum.z
            );

            // Testing Grounds is the fixed gameplay environment.  Do not move it to
            // the loaded Story.  The Story placement pass consumes this authored
            // +Z/front edge of world_holo_projector as its destination anchor and
            // moves/scales the complete Story there as one hierarchy.
            loadedWorldAttachmentAnchor=holoFrontAttachmentPoint.clone();
            worldAnchorPosition.set(0,0,0);
            worldAnchorSource='testing-grounds-authored:holo-front-destination';
            trace?.('info','Testing Grounds Story destination resolved',{
                floorMesh:String(groundFloorMesh.name||''),
                floorLayer:Number(groundFloorMesh.metadata?.layer),
                groundSource,
                floorBounds:{
                    min:{x:groundMinimum.x,y:groundMinimum.y,z:groundMinimum.z},
                    max:{x:groundMaximum.x,y:groundMaximum.y,z:groundMaximum.z}
                },
                loadedWorldGroundAnchor:{x:loadedWorldGroundAnchor.x,y:loadedWorldGroundAnchor.y,z:loadedWorldGroundAnchor.z},
                destinationAnchor:{x:holoFrontAttachmentPoint.x,y:holoFrontAttachmentPoint.y,z:holoFrontAttachmentPoint.z},
                attachmentMesh:'world_holo_projector:+Z-front-edge'
            });
        } else {
            // Standalone Build/combat sessions have no loaded World Floor named
            // Ground. Preserve their historical fixed anchor without introducing
            // scale; this branch is never used for additive loaded-world Test mode.
            const legacyCastleRoomsScale=0.1;
            const legacyCastleRoomsPosition=new BABYLON.Vector3(-36.45,12.7500001907,73.1);
            const historicalMatrix=BABYLON.Matrix.Compose(
                new BABYLON.Vector3(legacyCastleRoomsScale,legacyCastleRoomsScale,legacyCastleRoomsScale),
                BABYLON.Quaternion.Identity(),
                legacyCastleRoomsPosition
            );
            historicalMatrix.invert();
            const discardedScale=new BABYLON.Vector3();
            if(!historicalMatrix.decompose(discardedScale,worldAnchorRotation,worldAnchorPosition)){
                throw new Error('[ifplayer-rpg] Testing Grounds could not resolve standalone anchor');
            }
            worldAnchorSource='standalone-historical-anchor';
        }

        root.position.copyFrom(worldAnchorPosition);
        root.rotationQuaternion=worldAnchorRotation;
        root.scaling.copyFromFloats(1,1,1);
        root.computeWorldMatrix?.(true);
        loaderRoot.computeWorldMatrix?.(true);
        trace?.('info','Testing Grounds rigid world anchor resolved',{
            source:worldAnchorSource,
            position:{x:worldAnchorPosition.x,y:worldAnchorPosition.y,z:worldAnchorPosition.z},
            rotation:{x:worldAnchorRotation.x,y:worldAnchorRotation.y,z:worldAnchorRotation.z,w:worldAnchorRotation.w},
            sourceGround:{
                min:{x:sourceGroundMinimum.x,y:sourceGroundMinimum.y,z:sourceGroundMinimum.z},
                max:{x:sourceGroundMaximum.x,y:sourceGroundMaximum.y,z:sourceGroundMaximum.z}
            },
            cameraPolicy:'preserve-current-view'
        });

        // Babylon's glTF loader root contributes only its authored source handedness
        // conversion. The parent contributes the exact inverse historical Test basis.
        loaderRoot.parent=root;
        loaderRoot.computeWorldMatrix?.(true);
        sourceToWorldMatrix=loaderRoot.getWorldMatrix?.().clone?.();
        if (!sourceToWorldMatrix) {
            throw new Error('[ifplayer-rpg] Testing Grounds loader has no authored source-to-CIFWorld matrix');
        }
        // One adapter owns the authored Testing Grounds -> runtime world contract.
        // All generated fixtures and gameplay systems consume this adapter; they do
        // not independently reinterpret the master GLTF scale, origin, or handedness.
        worldSpaceAdapter=new CITestWorldSpaceAdapter({
            BABYLON,
            scene,
            authoredToWorldMatrix:sourceToWorldMatrix,
            authoredBaseY:baseY
        });
        scene.__cinterforgeWorldSpaceAdapter=worldSpaceAdapter;
        trace?.('info','Testing Grounds WorldSpaceAdapter ready',{
            sourceToCIFWorldMatrix:Array.from(sourceToWorldMatrix.m||[]),
            uniformPhysicalScale:worldSpaceAdapter.uniformScale,
            authoredBaseY:baseY,
            baseWorldY:worldSpaceAdapter.baseWorldY,
            contract:'fixed-scale Testing Grounds is anchored once; loaded CIFWorld remains untouched; runtime objects remain world-space thereafter'
        });

        const structuralMeshes=[];
        const sceneMeshes=(scene.meshes||[]).filter(mesh=>mesh && !preexistingMeshes.has(mesh) && mesh!==loaderRoot && String(mesh.name||'')!=='__root__');
        // Collision proxies are authored directly in the dependency-free master
        // GLTF. They own the same transforms as the visible replacement assets,
        // so physics never has to guess placement or wait for a GLB's mesh shape.
        // The loader hides a proxy only after its replacement has loaded; hidden
        // proxies remain enabled and are still the authoritative static colliders.
        const collisionProxies=sceneMeshes.filter(mesh=>
            mesh?.metadata?.testingGroundsCollisionProxy===true ||
            String(mesh?.name||'').startsWith('placeholder_box_') ||
            mesh?.metadata?.gltf?.extras?.cinterforge?.role==='external-asset-bounds'
        );

        for(const mesh of sceneMeshes){
            mesh.computeWorldMatrix?.(true);
            mesh.isPickable=true;
            mesh.metadata={...(mesh.metadata||{}),regression:true,regressionStructure:true,testingGrounds:true};
            structuralMeshes.push(mesh);
        }
        const placementNameFor=mesh=>{
            let node=mesh;
            while(node){
                const name=String(node?.name||'');
                if (name==='regression-ground') {
                    return name;
                }
                node=node.parent||null;
            }
            return '';
        };
        // External replacements are now the collision authority.  LoadSceneAsync
        // does not return until every successful replacement hierarchy has been
        // instantiated, parented, basis-corrected and fitted.  Build collision only
        // NOW, from those final render vertices in world space.  The authored
        // external-asset-bounds nodes remain placement metadata/proxies; they must
        // never become physics for a replacement that actually loaded.
        const assetCollisionCarriers=[];
        let assetColliderCount=0;

        const createReplacementWorldSpaceCollider=(placement,proxyMesh)=>{
            const replacementMeshes=(placement.getDescendants?.(false)||[]).filter(candidate=>{
                if(!candidate?.getVerticesData || !candidate?.getIndices){
                    return false;
                }
                if(candidate===proxyMesh || candidate?.metadata?.testingGroundsCollisionProxy===true){
                    return false;
                }
                const candidateName=String(candidate?.name||'');
                if(candidateName.startsWith('placeholder_box_') || candidateName.startsWith('__external_asset_bounds__')){
                    return false;
                }
                return Number(candidate.getTotalVertices?.()||0)>0;
            });
            if(!replacementMeshes.length){
                throw new Error(`[ifplayer-rpg] Testing Grounds replacement has no final render geometry for collision: ${String(placement?.name||proxyMesh?.name||'unnamed asset')}`);
            }

            const worldPositions=[];
            const worldIndices=[];
            let vertexOffset=0;
            let minimumWorld=null;
            let maximumWorld=null;
            for(const renderMesh of replacementMeshes){
                renderMesh.computeWorldMatrix?.(true);
                const positions=renderMesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
                const indices=renderMesh.getIndices?.();
                if(!positions?.length || !indices?.length){
                    continue;
                }
                const worldMatrix=renderMesh.getWorldMatrix();
                for(let positionOffset=0;positionOffset<positions.length;positionOffset+=3){
                    const worldPosition=BABYLON.Vector3.TransformCoordinates(
                        new BABYLON.Vector3(
                            Number(positions[positionOffset]),
                            Number(positions[positionOffset+1]),
                            Number(positions[positionOffset+2])
                        ),
                        worldMatrix
                    );
                    worldPositions.push(worldPosition.x,worldPosition.y,worldPosition.z);
                    if(!minimumWorld){
                        minimumWorld=worldPosition.clone();
                        maximumWorld=worldPosition.clone();
                    }else{
                        minimumWorld.minimizeInPlace(worldPosition);
                        maximumWorld.maximizeInPlace(worldPosition);
                    }
                }
                // BlockifiedStatic's render data carries explicit outward normals,
                // while its canonical render winding is opposite those normals.
                // Havok MESH collision uses geometric triangle winding, so reverse
                // each triangle in the collision-only copy.  Render geometry is not
                // touched.
                for(let triangleOffset=0;triangleOffset<indices.length;triangleOffset+=3){
                    worldIndices.push(
                        vertexOffset+Number(indices[triangleOffset]),
                        vertexOffset+Number(indices[triangleOffset+2]),
                        vertexOffset+Number(indices[triangleOffset+1])
                    );
                }
                vertexOffset+=positions.length/3;
            }
            if(!worldPositions.length || !worldIndices.length || !minimumWorld || !maximumWorld){
                throw new Error(`[ifplayer-rpg] Testing Grounds replacement produced no collision triangles: ${String(placement?.name||proxyMesh?.name||'unnamed asset')}`);
            }

            const collisionCarrier=new BABYLON.Mesh(
                `testing-grounds-replacement-physics-${assetColliderCount+1}`,
                scene
            );
            const collisionVertexData=new BABYLON.VertexData();
            collisionVertexData.positions=worldPositions;
            collisionVertexData.indices=worldIndices;
            collisionVertexData.applyToMesh(collisionCarrier,false);
            collisionCarrier.position.copyFromFloats(0,0,0);
            collisionCarrier.rotationQuaternion=BABYLON.Quaternion.Identity();
            collisionCarrier.scaling.copyFromFloats(1,1,1);
            collisionCarrier.visibility=0;
            // Keep the collision-only mesh logically visible/pickable so Babylon's
            // downward support ray can intersect the exact same triangles Havok uses.
            // visibility=0 keeps it out of the rendered image.
            collisionCarrier.isVisible=true;
            collisionCarrier.isPickable=true;
            collisionCarrier.metadata={
                regression:true,
                testingGrounds:true,
                testingGroundsAssetCollider:true,
                testingGroundsAssetCarrier:true,
                sourceProxy:String(proxyMesh?.name||''),
                sourcePlacement:String(placement?.name||''),
                collisionAuthority:'final-replacement-render-geometry'
            };
            collisionCarrier.computeWorldMatrix?.(true);
            const assetAggregate=new BABYLON.PhysicsAggregate(
                collisionCarrier,
                BABYLON.PhysicsShapeType.MESH,
                {mass:0,friction:.92,restitution:0},
                scene
            );
            collisionCarrier.metadata.regressionCollidable=true;
            physics.push(assetAggregate);
            assetCollisionCarriers.push(collisionCarrier);
            assetColliderCount+=1;
            return {collisionCarrier,replacementMeshes,minimumWorld,maximumWorld};
        };

        for(const proxyMesh of collisionProxies){
            if(placementNameFor(proxyMesh)==='regression-ground'){
                continue;
            }
            const placement=(()=>{
                let node=proxyMesh?.parent||null;
                while(node){
                    if(node?.metadata?.cinterforgeAssetObject===true){
                        return node;
                    }
                    node=node.parent||null;
                }
                return null;
            })();
            if(!placement){
                throw new Error(`[ifplayer-rpg] Testing Grounds collision proxy has no external-asset placement: ${String(proxyMesh?.name||'unnamed asset')}`);
            }
            const collisionResult=createReplacementWorldSpaceCollider(placement,proxyMesh);
            proxyMesh.metadata={
                ...(proxyMesh.metadata||{}),
                testingGroundsCollisionDisabled:true,
                testingGroundsAssetCollider:false
            };
            trace?.('info','Testing Grounds final replacement collider ready',{
                placement:String(placement.name||''),
                proxy:String(proxyMesh.name||''),
                carrier:String(collisionResult.collisionCarrier.name||''),
                renderMeshes:collisionResult.replacementMeshes.length,
                min:{x:collisionResult.minimumWorld.x,y:collisionResult.minimumWorld.y,z:collisionResult.minimumWorld.z},
                max:{x:collisionResult.maximumWorld.x,y:collisionResult.maximumWorld.y,z:collisionResult.maximumWorld.z}
            });
        }
        trace?.('info','Testing Grounds placed asset colliders ready',{
            colliders:assetColliderCount,
            authority:'final-replacement-render-geometry',
            ground:'regression-ground'
        });
        if (!structuralMeshes.length) {
            throw new Error('[ifplayer-rpg] TestingGrounds/testing_grounds.gltf loaded no external structural meshes');
        }
        trace?.('info','Testing Grounds local scene loaded',{url:structureUrl,structuralMeshes:structuralMeshes.length});

        // Dynamic tree collision slalom. Trees remain runtime objects because we
        // will eventually swap these placeholders for authored object assets.
        for(let i=0;i<7;i++){
            const x=(16.5+(i%2)*2.2)*B, z=(-8.5+i*2.55)*B;
            cylinder(`tree-trunk-${i+1}`,[x,baseY+1.5*B,z],3*B,.8*B,mats.tree);
            const crown=BABYLON.MeshBuilder.CreateSphere(`tree-crown-${i+1}`,{diameter:2.4*B*worldSpaceAdapter.uniformScale,segments:8},scene);
            crown.parent=runtimeFixtureRoot;
                crown.position.copyFrom(sourcePoint(x,baseY+3.5*B,z));
                crown.material=mats.leaves;
                crown.isPickable=false;
        }

        // Minecraft-like run-through pickup lane.
        const makePickup=(kind,index,pos)=>{
            const shape=kind==='gem' ? BABYLON.MeshBuilder.CreatePolyhedron(`pickup-${kind}-${index}`,{type:1,size:B*.32*worldSpaceAdapter.uniformScale},scene) : BABYLON.MeshBuilder.CreateBox(`pickup-${kind}-${index}`,{size:B*.42*worldSpaceAdapter.uniformScale},scene);
            shape.parent=runtimeFixtureRoot;
                shape.position.copyFrom(sourcePoint(...pos));
                shape.material=mats[kind]||mats.marker;
                shape.isPickable=true;
            shape.metadata={regression:true,pickupKind:kind,pickupId:`${kind}-${index}`};
            pickups.push({mesh:shape,kind,id:shape.metadata.pickupId,baseY:shape.position.y,phase:index*.8,pickupCooldownUntil:0,aggregate:null});
                return shape;
        };
        // Runtime replacements inherit portable asset identity, so searching the
        // complete shared scene by words such as "house" or "tower" can select
        // both the authored placement and its replacement hierarchy (or even nodes
        // from the loaded Story). Gameplay fixtures must be derived from the
        // Testing Grounds MASTER placements only.
        const importedPlacementNodes=[...(imported.transformNodes||[]),...(imported.meshes||[])];
        const testingGroundsMasterDocument=importedPlacementNodes
            .map(node=>node?.metadata?.cinterforgeMasterDocument)
            .find(document=>Array.isArray(document?.nodes) && document.nodes.some(node=>String(node?.name||'')==='regression-ground'));
        if(!testingGroundsMasterDocument){
            throw new Error('[ifplayer-rpg] Testing Grounds master document metadata is unavailable for semantic placement discovery');
        }
        const authoredPlacementName=node=>{
            const document=node?.metadata?.cinterforgeMasterDocument;
            const nodeIndex=Number(node?.metadata?.cinterforgeMasterNodeIndex);
            if(document!==testingGroundsMasterDocument || !Number.isInteger(nodeIndex) || nodeIndex<0){
                return '';
            }
            return String(document.nodes?.[nodeIndex]?.name||'');
        };
        const authoredSemanticPlacements=token=>{
            const normalizedToken=String(token||'').trim().toLowerCase();
            const placements=[];
            const seenNodeIndexes=new Set();
            for(const node of importedPlacementNodes){
                const nodeIndex=Number(node?.metadata?.cinterforgeMasterNodeIndex);
                const authoredName=authoredPlacementName(node);
                if(!authoredName.toLowerCase().includes(normalizedToken) || seenNodeIndexes.has(nodeIndex)){
                    continue;
                }
                seenNodeIndexes.add(nodeIndex);
                placements.push(node);
            }
            return placements;
        };

        const worldBoundsForNode=node=>{
            node.computeWorldMatrix?.(true);
            const meshes=[];
            if(node.getBoundingInfo?.()) meshes.push(node);
            for(const child of node.getChildMeshes?.(false)||[]){
                child.computeWorldMatrix?.(true);
                if(child.getBoundingInfo?.()) meshes.push(child);
            }
            if(!meshes.length) return null;
            const minimum=new BABYLON.Vector3(Number.POSITIVE_INFINITY,Number.POSITIVE_INFINITY,Number.POSITIVE_INFINITY);
            const maximum=new BABYLON.Vector3(Number.NEGATIVE_INFINITY,Number.NEGATIVE_INFINITY,Number.NEGATIVE_INFINITY);
            for(const mesh of meshes){
                const bounds=mesh.getBoundingInfo().boundingBox;
                minimum.minimizeInPlace(bounds.minimumWorld);
                maximum.maximizeInPlace(bounds.maximumWorld);
            }
            return {minimum,maximum,center:minimum.add(maximum).scale(.5)};
        };

        // Inventory fixtures belong with the authored houses and puzzle props, not
        // in the open field beside the road. Discover the live House placements and
        // place the regression pickups around their exterior bounds. This keeps the
        // inventory exercise attached to the authored neighborhood when Kevin moves
        // the houses in Testing Grounds, without requiring a synthetic "Puzzle" tag.
        const houseNodes=authoredSemanticPlacements('house');
        const houseBounds=houseNodes.map(worldBoundsForNode).filter(Boolean);
        if(!houseBounds.length){
            throw new Error('[ifplayer-rpg] Testing Grounds has no authored House placements for inventory fixtures');
        }
        const inverseSourceMatrix=sourceToWorldMatrix.clone();
        inverseSourceMatrix.invert();
        const pickupOffsets=[
            [-1.25,-.80],
            [1.20,-.65],
            [-1.10,.90],
            [1.25,.80],
            [0,-1.25]
        ];
        const kinds=spec.pickupKinds;
        const pickupCount=10;
        for(let i=0;i<pickupCount;i++){
            const bounds=houseBounds[i%houseBounds.length];
            const [offsetX,offsetZ]=pickupOffsets[Math.floor(i/houseBounds.length)%pickupOffsets.length];
            const halfWidth=Math.max(B,(bounds.maximum.x-bounds.minimum.x)*.5);
            const halfDepth=Math.max(B,(bounds.maximum.z-bounds.minimum.z)*.5);
            const worldPoint=new BABYLON.Vector3(
                bounds.center.x+offsetX*(halfWidth+.85*B*worldSpaceAdapter.uniformScale),
                bounds.minimum.y+B*(.65+(i%2)*.18)*worldSpaceAdapter.uniformScale,
                bounds.center.z+offsetZ*(halfDepth+.85*B*worldSpaceAdapter.uniformScale)
            );
            const authoredPoint=BABYLON.Vector3.TransformCoordinates(worldPoint,inverseSourceMatrix);
            makePickup(kinds[i%kinds.length],i+1,[authoredPoint.x,authoredPoint.y,authoredPoint.z]);
        }
        trace?.('info','Inventory fixtures scattered around authored houses',{count:pickupCount,houses:houseBounds.length});

        // Interactive doors attach to every authored House placement. Local +Z is
        // deterministic, so rotating the house controls which face receives its door.
        const makeWorldDoor=(name,worldPosition,yaw)=>{
            const width=1.45*B*worldSpaceAdapter.uniformScale;
            const mesh=BABYLON.MeshBuilder.CreateBox(name,{width,height:2.45*B*worldSpaceAdapter.uniformScale,depth:.18*B*worldSpaceAdapter.uniformScale},scene);
            mesh.parent=runtimeFixtureRoot;
            mesh.position.copyFrom(worldPosition);
            mesh.rotation.y=yaw;
            mesh.material=mats.wood;
            mesh.isPickable=true;
            mesh.metadata={regression:true,regressionDoor:true,displayName:'Door'};
            const record={mesh,open:false,aggregate:null,width,closedPosition:worldPosition.clone(),closedYaw:yaw};
            record.aggregate=aggregate(mesh)||null;
            doors.push(record);
        };
        for(let houseIndex=0;houseIndex<houseNodes.length;houseIndex++){
            const houseNode=houseNodes[houseIndex];
            const bounds=worldBoundsForNode(houseNode);
            if(!bounds) continue;
            const normal=BABYLON.Vector3.TransformNormal(new BABYLON.Vector3(0,0,1),houseNode.getWorldMatrix?.()||BABYLON.Matrix.Identity());
            normal.y=0;
            if(normal.lengthSquared()<1e-8) normal.copyFromFloats(0,0,1);
            normal.normalize();
            const extents=bounds.maximum.subtract(bounds.minimum).scale(.5);
            const faceDistance=Math.abs(normal.x)*extents.x+Math.abs(normal.z)*extents.z+.10*B*worldSpaceAdapter.uniformScale;
            const position=bounds.center.add(normal.scale(faceDistance));
            position.y=bounds.minimum.y+1.225*B*worldSpaceAdapter.uniformScale;
            makeWorldDoor(`house-door-${houseIndex+1}`,position,Math.atan2(normal.x,normal.z));
        }
        trace?.('info','Programmatic house doors attached',{houses:houseNodes.length,doors:doors.length,face:'local +Z'});

        // Towers are authored Testing Grounds content; ladders are programmatic
        // regression fixtures. Discover every authored tower by portable placement/
        // asset identity so rearranging or adding towers in the GLTF automatically
        // changes where ladders are generated without hard-coded coordinates.
        const sceneNodes=importedPlacementNodes;
        const placementIdentities=node=>{
            const assetPath=String(node?.metadata?.cinterforgeAssetPath||'');
            const assetFilename=assetPath.split('/').pop()?.replace(/\.[^.]+$/,'')||'';
            return [
                node?.name,
                authoredPlacementName(node),
                node?.metadata?.cinterforgeAssetName,
                assetPath,
                assetFilename
            ].map(value=>String(value||'').trim()).filter(Boolean);
        };
        const isTowerPlacement=node=>placementIdentities(node).some(value=>
            value.toLowerCase().split(/[^a-z0-9]+/).includes('tower')
        );

        // Child meshes inherit external-asset metadata, so keep only the highest
        // matching node for each live placement. This yields one ladder per tower.
        const towerNodes=authoredSemanticPlacements('tower').filter(isTowerPlacement);
        if (!towerNodes.length) {
            const availableAssetIdentities=sceneNodes
                .filter(node=>node?.metadata?.cinterforgeAssetObject===true)
                .map(node=>({
                    placement:authoredPlacementName(node)||String(node?.name||''),
                    asset:String(node?.metadata?.cinterforgeAssetName||''),
                    path:String(node?.metadata?.cinterforgeAssetPath||'')
                }));
            throw new Error(`[ifplayer-rpg] Testing Grounds has no authored tower placements; external assets=${JSON.stringify(availableAssetIdentities)}`);
        }

        // Arena towers are the round combat-enclosure towers. Their authored
        // local +Z face remains authoritative. The other tower placements form the
        // central traversal group; point those ladders toward that group's center so
        // every ladder is reachable from inside the course.
        const isArenaTowerPlacement=node=>placementIdentities(node).some(value=>
            String(value).toLowerCase().includes('arena_tower_placeholder')
        );
        const traversalTowerNodes=towerNodes.filter(node=>!isArenaTowerPlacement(node));
        const traversalTowerCenter=traversalTowerNodes.length
            ? traversalTowerNodes.reduce((center,node)=>{
                const bounds=worldBoundsForNode(node);
                if (bounds) {
                    center.x+=bounds.center.x;
                    center.z+=bounds.center.z;
                    center.count++;
                }
                return center;
            },{x:0,z:0,count:0})
            : {x:0,z:0,count:0};
        if (traversalTowerCenter.count) {
            traversalTowerCenter.x/=traversalTowerCenter.count;
            traversalTowerCenter.z/=traversalTowerCenter.count;
        }

        const ladders=[];
        const ladderStyles=[
            {id:'classic',widthScale:.45,maxWidth:1.55*worldSpaceAdapter.uniformScale,railThickness:.14*worldSpaceAdapter.uniformScale,rungThickness:.11*worldSpaceAdapter.uniformScale,rungSpacing:.48*worldSpaceAdapter.uniformScale,material:mats.wood},
            {id:'wide',widthScale:.58,maxWidth:1.90*worldSpaceAdapter.uniformScale,railThickness:.16*worldSpaceAdapter.uniformScale,rungThickness:.12*worldSpaceAdapter.uniformScale,rungSpacing:.56*worldSpaceAdapter.uniformScale,material:mats.stair},
            {id:'narrow',widthScale:.34,maxWidth:1.25*worldSpaceAdapter.uniformScale,railThickness:.11*worldSpaceAdapter.uniformScale,rungThickness:.09*worldSpaceAdapter.uniformScale,rungSpacing:.42*worldSpaceAdapter.uniformScale,material:mats.wood}
        ];

        const createWorldLadderPart=(name,position,size,material,attachedTo,styleId,yaw=0)=>{
            const part=BABYLON.MeshBuilder.CreateBox(name,{width:size.x,height:size.y,depth:size.z},scene);
            part.parent=runtimeFixtureRoot;
            part.position.copyFrom(position);
            part.rotation.y=yaw;
            part.material=material;
            part.isPickable=false;
            part.metadata={
                regression:true,
                regressionLadder:true,
                attachedTo,
                ladderStyle:styleId
            };
            return part;
        };

        for (let towerIndex=0;towerIndex<towerNodes.length;towerIndex++) {
            const towerNode=towerNodes[towerIndex];
            const towerName=authoredPlacementName(towerNode) || String(towerNode?.metadata?.cinterforgeAssetName||towerNode?.name||`tower-${towerIndex+1}`);
            towerNode.computeWorldMatrix?.(true);

            const towerMeshes=[];
            if (towerNode.getBoundingInfo?.()) {
                towerMeshes.push(towerNode);
            }
            for (const child of towerNode.getChildMeshes?.(false)||[]) {
                child.computeWorldMatrix?.(true);
                if (child.getBoundingInfo?.()) {
                    towerMeshes.push(child);
                }
            }
            if (!towerMeshes.length) {
                trace?.('warn','Tower has no mesh bounds; ladder skipped',{tower:towerName});
                continue;
            }

            const towerMinimum=new BABYLON.Vector3(Number.POSITIVE_INFINITY,Number.POSITIVE_INFINITY,Number.POSITIVE_INFINITY);
            const towerMaximum=new BABYLON.Vector3(Number.NEGATIVE_INFINITY,Number.NEGATIVE_INFINITY,Number.NEGATIVE_INFINITY);
            for (const towerMesh of towerMeshes) {
                const bounds=towerMesh.getBoundingInfo().boundingBox;
                towerMinimum.minimizeInPlace(bounds.minimumWorld);
                towerMaximum.maximizeInPlace(bounds.maximumWorld);
            }

            const style=ladderStyles[towerIndex%ladderStyles.length];
            const towerWidth=Math.max(.5,towerMaximum.x-towerMinimum.x);
            const towerDepth=Math.max(.5,towerMaximum.z-towerMinimum.z);
            const ladderBottomY=towerMinimum.y+.15*worldSpaceAdapter.uniformScale;
            const ladderTopY=towerMaximum.y-.20*worldSpaceAdapter.uniformScale;
            const ladderHeight=Math.max(.8*worldSpaceAdapter.uniformScale,ladderTopY-ladderBottomY);
            const ladderCenterY=(ladderBottomY+ladderTopY)*.5;
            const railThickness=style.railThickness;
            const rungThickness=style.rungThickness;
            const slug=towerName.toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-|-$/g,'')||`tower-${towerIndex+1}`;

            // Round Arena towers keep their authored local +Z ladder face. For the
            // non-round traversal towers, choose the face aimed at the center of the
            // tower group so all ladders are approached from the inside.
            const towerWorldMatrix=towerNode.getWorldMatrix?.() || BABYLON.Matrix.Identity();
            const authoredXAxis=BABYLON.Vector3.TransformNormal(BABYLON.Axis.X,towerWorldMatrix);
            const authoredZAxis=BABYLON.Vector3.TransformNormal(BABYLON.Axis.Z,towerWorldMatrix);
            authoredXAxis.y=0;
            authoredZAxis.y=0;
            authoredXAxis.normalize();
            authoredZAxis.normalize();

            let localLateralAxis=authoredXAxis.clone();
            let localNormalAxis=authoredZAxis.clone();
            if (!isArenaTowerPlacement(towerNode) && traversalTowerCenter.count) {
                const towerCenterX=(towerMinimum.x+towerMaximum.x)*.5;
                const towerCenterZ=(towerMinimum.z+towerMaximum.z)*.5;
                const directionToCourseCenter=new BABYLON.Vector3(
                    traversalTowerCenter.x-towerCenterX,
                    0,
                    traversalTowerCenter.z-towerCenterZ
                );
                if (directionToCourseCenter.lengthSquared()>1e-6) {
                    directionToCourseCenter.normalize();

                    // Pick one of the tower's four real wall faces. Do not point the
                    // ladder directly at the course center: that can create a diagonal
                    // ladder floating off a rectangular tower. The selected normal is
                    // the authored wall normal whose outward direction most closely
                    // faces the middle of the traversal group.
                    const wallFaces=[
                        {normal:authoredZAxis.clone(),lateral:authoredXAxis.clone()},
                        {normal:authoredZAxis.scale(-1),lateral:authoredXAxis.scale(-1)},
                        {normal:authoredXAxis.clone(),lateral:authoredZAxis.scale(-1)},
                        {normal:authoredXAxis.scale(-1),lateral:authoredZAxis.clone()}
                    ];
                    let middleFacingWall=wallFaces[0];
                    let bestAlignment=BABYLON.Vector3.Dot(middleFacingWall.normal,directionToCourseCenter);
                    for (const wallFace of wallFaces.slice(1)) {
                        const alignment=BABYLON.Vector3.Dot(wallFace.normal,directionToCourseCenter);
                        if (alignment>bestAlignment) {
                            middleFacingWall=wallFace;
                            bestAlignment=alignment;
                        }
                    }
                    localNormalAxis=middleFacingWall.normal;
                    localLateralAxis=middleFacingWall.lateral;
                }
            }
            localLateralAxis.y=0;
            localNormalAxis.y=0;
            if (localLateralAxis.lengthSquared()<1e-6 || localNormalAxis.lengthSquared()<1e-6) {
                trace?.('warn','Tower has unusable authored orientation; ladder skipped',{tower:towerName});
                continue;
            }
            localLateralAxis.normalize();
            localNormalAxis.normalize();

            const towerCenterX=(towerMinimum.x+towerMaximum.x)*.5;
            const towerCenterZ=(towerMinimum.z+towerMaximum.z)*.5;
            const halfTowerWidth=towerWidth*.5;
            const halfTowerDepth=towerDepth*.5;
            const projectedNormalExtent=Math.abs(localNormalAxis.x)*halfTowerWidth+Math.abs(localNormalAxis.z)*halfTowerDepth;
            const projectedLateralExtent=Math.abs(localLateralAxis.x)*halfTowerWidth+Math.abs(localLateralAxis.z)*halfTowerDepth;
            const faceSpan=projectedLateralExtent*2;
            const ladderWidth=Math.min(style.maxWidth,Math.max(.72*worldSpaceAdapter.uniformScale,faceSpan*style.widthScale));
            const railOffset=ladderWidth*.5;
            const faceOffset=projectedNormalExtent+.10*worldSpaceAdapter.uniformScale;
            const centerX=towerCenterX+localNormalAxis.x*faceOffset;
            const centerZ=towerCenterZ+localNormalAxis.z*faceOffset;
            const lateralAxis=localLateralAxis;
            const normalAxis=localNormalAxis;
            const ladderYaw=Math.atan2(lateralAxis.z,lateralAxis.x);

            for (const railSign of [-1,1]) {
                const railPosition=new BABYLON.Vector3(centerX,ladderCenterY,centerZ);
                railPosition.addInPlace(lateralAxis.scale(railOffset*railSign));
                createWorldLadderPart(
                    `${slug}-ladder-${style.id}-rail-${railSign<0?'left':'right'}`,
                    railPosition,
                    new BABYLON.Vector3(railThickness,ladderHeight,railThickness),
                    style.material,
                    towerName,
                    style.id,
                    ladderYaw
                );
            }

            const rungCount=Math.floor(ladderHeight/style.rungSpacing);
            for (let rungIndex=0;rungIndex<=rungCount;rungIndex++) {
                const rungPosition=new BABYLON.Vector3(centerX,ladderBottomY+rungIndex*style.rungSpacing,centerZ);
                const rungSize=new BABYLON.Vector3(ladderWidth+railThickness,rungThickness,rungThickness);
                createWorldLadderPart(
                    `${slug}-ladder-${style.id}-rung-${rungIndex+1}`,
                    rungPosition,
                    rungSize,
                    style.material,
                    towerName,
                    style.id,
                    ladderYaw
                );
            }

            ladders.push({
                id:`${slug}-${style.id}`,
                attachedTo:towerName,
                style:style.id,
                x:centerX,
                z:centerZ,
                minY:ladderBottomY,
                maxY:ladderTopY,
                bottomDetachY:ladderBottomY+2.05*worldSpaceAdapter.uniformScale,
                halfWidth:ladderWidth*.68,
                halfDepth:.70*worldSpaceAdapter.uniformScale,
                lateralAxis,
                normalAxis
            });
            trace?.('info','Tower programmatic ladder attached',{
                attachedTo:towerName,
                style:style.id,
                x:centerX,
                z:centerZ,
                minY:ladderBottomY,
                maxY:ladderTopY,
                rungCount:rungCount+1
            });
        }
        if (!ladders.length) {
            throw new Error('[ifplayer-rpg] Tower placements were found but none had usable mesh bounds for ladder attachment');
        }

        // The four Arena_Tower_Placeholder placements define the corners of the
        // southern walled combat enclosure. Keep this semantic and data-driven:
        // Kevin can move the authored arena as a unit without creating another
        // set of hard-coded regression coordinates. CIFPlayerRPG consumes these
        // bounds when it creates and updates the programmatic Slime wave.
        const arenaTowerNodes=towerNodes.filter(node=>
            placementIdentities(node).some(value=>String(value).toLowerCase().includes('arena_tower_placeholder'))
        );
        if (arenaTowerNodes.length>=4) {
            const arenaCenters=arenaTowerNodes.map(node=>{
                node.computeWorldMatrix?.(true);
                const meshes=[];
                if (node.getBoundingInfo?.()) {
                    meshes.push(node);
                }
                for (const child of node.getChildMeshes?.(false)||[]) {
                    child.computeWorldMatrix?.(true);
                    if (child.getBoundingInfo?.()) {
                        meshes.push(child);
                    }
                }
                const minimum=new BABYLON.Vector3(Number.POSITIVE_INFINITY,Number.POSITIVE_INFINITY,Number.POSITIVE_INFINITY);
                const maximum=new BABYLON.Vector3(Number.NEGATIVE_INFINITY,Number.NEGATIVE_INFINITY,Number.NEGATIVE_INFINITY);
                for (const mesh of meshes) {
                    const bounds=mesh.getBoundingInfo().boundingBox;
                    minimum.minimizeInPlace(bounds.minimumWorld);
                    maximum.maximizeInPlace(bounds.maximumWorld);
                }
                return minimum.add(maximum).scale(.5);
            }).filter(center=>Number.isFinite(center.x)&&Number.isFinite(center.z));
            if (arenaCenters.length>=4) {
                const minX=Math.min(...arenaCenters.map(center=>center.x));
                const maxX=Math.max(...arenaCenters.map(center=>center.x));
                const minZ=Math.min(...arenaCenters.map(center=>center.z));
                const maxZ=Math.max(...arenaCenters.map(center=>center.z));
                const wallInset=Math.max(.75,B*.45);
                scene.__cinterforgeCombatArenaBounds={
                    minX:minX+wallInset,
                    maxX:maxX-wallInset,
                    minZ:minZ+wallInset,
                    maxZ:maxZ-wallInset
                };
                trace?.('info','Regression Slime arena bounds resolved from Arena towers',scene.__cinterforgeCombatArenaBounds);
            }
        } else {
            trace?.('warn','Regression Slime arena not installed; expected four Arena_Tower_Placeholder placements',{found:arenaTowerNodes.length});
        }

        // Combat fixtures belong inside the authored arena. Resolve fixture positions
        // from the same Arena_Tower_Placeholder bounds used by the Slime wave so
        // moving the arena in Testing Grounds moves the NPC, barrel and their
        // instructional markers with it.
        const arenaFixtureSourcePoint=(normalizedX,normalizedZ,height)=>{
            const bounds=scene.__cinterforgeCombatArenaBounds;
            if(!bounds){
                throw new Error('[ifplayer-rpg] Combat fixtures require authored Arena_Tower_Placeholder bounds');
            }
            const worldPoint=new BABYLON.Vector3(
                bounds.minX+(bounds.maxX-bounds.minX)*normalizedX,
                worldSpaceAdapter.baseWorldY+height*worldSpaceAdapter.uniformScale,
                bounds.minZ+(bounds.maxZ-bounds.minZ)*normalizedZ
            );
            return BABYLON.Vector3.TransformCoordinates(worldPoint,inverseSourceMatrix);
        };
        const combatSignPoint=arenaFixtureSourcePoint(.50,.22,B*.5);
        const barrelPoint=arenaFixtureSourcePoint(.34,.58,B*.8);
        const barrelSignPoint=arenaFixtureSourcePoint(.34,.46,B*.5);
        const npcPoint=arenaFixtureSourcePoint(.66,.58,B*1.0);
        const npcSignPoint=arenaFixtureSourcePoint(.66,.46,B*.5);

        // Install OpenRPG's own enemy/health/targeting/VFX stack in Build.
        // No CinterForge proxy combat targets are created here.
        await window.CIFPlayerRPG?.EnsureCombatSceneAssets?.(scene,manager,{blockifyOnly:true});
        combatTargets.push(...(scene.__cinterforgeOpenRPGEnemies||[]));
        sign('combat',[combatSignPoint.x,combatSignPoint.y,combatSignPoint.z],'Combat Range \u00b7 ` Combat Hotbar \u00b7 Left Click Attack/Cast \u00b7 C Combo \u00b7 H Heavy');

        // Training-scene breakable mechanic, reduced to a deterministic fixture.
        // This preserves the real Health -> death -> parent.break flow without
        // carrying Training's large environment, fractured barrel asset, GUI,
        // post-processing, sound demo, or duplicate combat setup into IFPlayer.
        const Health=window.CIFPlayerRPG?.combatRuntime?.Health;
        if(typeof Health==='function'){
            const barrel=cylinder('breakable-barrel',[barrelPoint.x,barrelPoint.y,barrelPoint.z],1.6*B,.95*B,mats.wood);
            barrel.metadata={...(barrel.metadata||{}),regression:true,displayName:'Breakable Barrel',regressionBreakable:true};
            const barrelAggregate=physics[physics.length-1]||null;
            barrel.break=(damage=10)=>{
                try{barrelAggregate?.dispose?.();
                } catch (_) {
                }
                const center=barrel.getAbsolutePosition?.().clone?.()||barrel.position.clone();
                for(let i=0;i<8;i++){
                    const piece=BABYLON.MeshBuilder.CreateBox(`barrel-piece-${i+1}`,{size:B*.28*worldSpaceAdapter.uniformScale},scene);
                    piece.parent=runtimeFixtureRoot;
                        piece.position.copyFrom(center);
                        piece.position.x+=(i%2?1:-1)*B*.12*worldSpaceAdapter.uniformScale;
                        piece.position.y+=Math.floor(i/4)*B*.12*worldSpaceAdapter.uniformScale;
                        piece.position.z+=((i>>1)%2?1:-1)*B*.12*worldSpaceAdapter.uniformScale;
                    piece.material=mats.wood;
                    piece.isPickable=false;
                    try{
                        if(BABYLON.PhysicsAggregate&&BABYLON.PhysicsShapeType){
                            const a=new BABYLON.PhysicsAggregate(piece,BABYLON.PhysicsShapeType.BOX,{mass:.22,friction:.55,restitution:.12},scene);
                                physics.push(a);
                            const angle=(i/8)*Math.PI*2,force=Math.max(B*.28,Math.min(B*.8,Number(damage)||10));
                            a.body?.applyImpulse?.(new BABYLON.Vector3(Math.cos(angle)*force,B*.38+((i%3)*B*.08),Math.sin(angle)*force),piece.getAbsolutePosition());
                        }
                    } catch (_) {
                    }
                    setTimeout(()=>{try{piece.dispose();}catch(_){}},12000);
                }
                window.CIFPlayerRPG?.SetStatus?.('Combat \u00b7 Breakable Barrel destroyed');
            };
            barrel.health=new Health('Breakable Barrel',20,barrel);
            combatTargets.push(barrel);
            sign('breakable',[barrelSignPoint.x,barrelSignPoint.y,barrelSignPoint.z],'Breakable / Health Test \u00b7 target with V \u00b7 attack until it fractures');
        }

        // A lightweight regression adapter around the retained NPC class. The
        // old Training/Castle scenes used a large VAT/navmesh world merely to
        // expose NPC dialog/editing. Here the same NPC data/editor behavior is
        // reachable from one deterministic target while visual/navigation VAT
        // is exercised separately by the retained Character Animations.
        try{
            const base=window.CIFPlayerRPG?.RuntimeBase?.();
            if(base){
                const npcModule=await (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(`${base}/Runtime/Engine/NPC/npc.js?cinterforge_regression=1`);
                const body=cylinder('npc-editor-target',[npcPoint.x,npcPoint.y,npcPoint.z],2.0*B,.78*B,mats.plaster,{collide:false});
                body.metadata={...(body.metadata||{}),regression:true,displayName:'Test NPC'};
                const dummyHealth={health:60,maxHealth:60,isAlive:true,setMaxHealth(value){this.maxHealth=Math.max(1,Number(value)||1);
                    this.health=this.maxHealth;
                    },rangeCheck:body};
                const npc=new npcModule.NPC('regression-npc','guard',scene,dummyHealth);
                npc._transform=body;
                npc.scene=scene;
                npc.home=body.position.clone();
                npc.health=dummyHealth;
                // The editor itself is what this fixture validates. Navigation,
                // VAT rendering and combat have their own retained subsystems.
                npc.goto=position=>{if(position)body.position.copyFrom(position);
                };
                npc.turnto=()=>{};
                    npc.playResponse=()=>{};
                    npc.playEnterConversation=()=>{};
                    npc.playExitConversation=()=>{};
                body.metadata.npc=npc;
                sign('npc-editor',[npcSignPoint.x,npcSignPoint.y,npcSignPoint.z],'NPC Editor Test \u00b7 V target \u00b7 J editor');
            }
        }catch(error){console.warn('[ifplayer-rpg] regression NPC editor fixture unavailable',error);
        }

        // Environmental current belongs in a recognizable body of water, not in
        // an unexplained blue strip beside the central fountain. Place a shallow
        // lake in the open exterior corner beyond the authored combat arena. The
        // arena towers remain the semantic anchor, so Kevin can move the arena and
        // this physics demonstration follows that part of Testing Grounds.
        const arenaBounds=scene.__cinterforgeCombatArenaBounds;
        if(!arenaBounds){
            throw new Error('[ifplayer-rpg] Environmental Current lake requires authored Arena_Tower_Placeholder bounds');
        }
        const lakeRadiusX=5.8*B*worldSpaceAdapter.uniformScale;
        const lakeRadiusZ=4.2*B*worldSpaceAdapter.uniformScale;
        const lakeCenter=new BABYLON.Vector3(
            arenaBounds.minX-lakeRadiusX-13.0*B*worldSpaceAdapter.uniformScale,
            worldSpaceAdapter.baseWorldY+.08*B*worldSpaceAdapter.uniformScale,
            arenaBounds.minZ-lakeRadiusZ-10.0*B*worldSpaceAdapter.uniformScale
        );
        // Give the current test a real basin rather than a floating water skin.
        // The basin floor sits just below the water and owns collision, so a
        // player entering the lake has solid support instead of falling through
        // the world. The slightly larger stone rim makes the shoreline readable
        // from above without obstructing entry into the water.
        const basinFloor=BABYLON.MeshBuilder.CreateCylinder('environment-current-lake-basin',{
            height:.30*B*worldSpaceAdapter.uniformScale,
            diameter:2,
            tessellation:20
        },scene);
        basinFloor.parent=runtimeFixtureRoot;
        basinFloor.position.copyFrom(lakeCenter);
        basinFloor.position.y-=.20*B*worldSpaceAdapter.uniformScale;
        basinFloor.scaling.copyFromFloats(lakeRadiusX*1.03,1,lakeRadiusZ*1.03);
        basinFloor.material=mats.stone;
        basinFloor.metadata={
            ...(basinFloor.metadata||{}),
            regression:true,
            displayName:'Environmental Current Lake Basin',
            regressionEnvironment:true
        };
        aggregate(basinFloor,{friction:.88,restitution:0});

        const basinRim=BABYLON.MeshBuilder.CreateTorus('environment-current-lake-rim',{
            diameter:2,
            thickness:.10,
            tessellation:32
        },scene);
        basinRim.parent=runtimeFixtureRoot;
        basinRim.position.copyFrom(lakeCenter);
        basinRim.position.y-=.01*B*worldSpaceAdapter.uniformScale;
        basinRim.scaling.copyFromFloats(lakeRadiusX*1.06,.55*B*worldSpaceAdapter.uniformScale,lakeRadiusZ*1.06);
        basinRim.material=mats.stone;
        basinRim.isPickable=false;
        basinRim.metadata={
            ...(basinRim.metadata||{}),
            regression:true,
            displayName:'Environmental Current Lake Rim',
            regressionEnvironment:true
        };

        const lakeVisual=BABYLON.MeshBuilder.CreateCylinder('environment-current-lake',{
            height:.14*B*worldSpaceAdapter.uniformScale,
            diameter:2,
            tessellation:20
        },scene);
        lakeVisual.parent=runtimeFixtureRoot;
        lakeVisual.position.copyFrom(lakeCenter);
        lakeVisual.scaling.copyFromFloats(lakeRadiusX,1,lakeRadiusZ);
        lakeVisual.material=mats.water;
        lakeVisual.visibility=.62;
        lakeVisual.isPickable=false;
        lakeVisual.metadata={
            ...(lakeVisual.metadata||{}),
            regression:true,
            displayName:'Environmental Current Test Lake',
            regressionEnvironment:true
        };

        const currentHalf=new BABYLON.Vector3(lakeRadiusX*.86,1.1*B*worldSpaceAdapter.uniformScale,lakeRadiusZ*.82);
        const currentDirection=sourceVector(1,0,0).scale(B*.58*worldSpaceAdapter.uniformScale);
        environmentZones.push({
            id:'water-current',
            label:'Environmental Current Test',
            center:lakeCenter.clone(),
            half:currentHalf,
            current:currentDirection
        });
        const lakeSignWorld=new BABYLON.Vector3(
            lakeCenter.x-lakeRadiusX*.92,
            worldSpaceAdapter.baseWorldY+B*.5*worldSpaceAdapter.uniformScale,
            lakeCenter.z
        );
        const lakeSignSource=BABYLON.Vector3.TransformCoordinates(lakeSignWorld,inverseSourceMatrix);
        sign('current',[lakeSignSource.x,lakeSignSource.y,lakeSignSource.z],'Environmental Current Test \u00b7 enter the lake to feel the current');

        // Environmental damage fixture distilled from the old lava/demo worlds.
        // It exercises the real Hero Health.takeDamage -> death -> reset path and
        // deliberately contains no world-builder or demo-scene machinery.
        const hazardCenterSource=new BABYLON.Vector3(1.5*B,baseY+.25*B,-13*B);
        const hazardCenter=sourcePoint(hazardCenterSource.x,hazardCenterSource.y,hazardCenterSource.z);
        const hazardHalf=new BABYLON.Vector3(2.4*B,1.1*B,2.0*B).scale(worldSpaceAdapter.uniformScale);
        const hazardVisual=box('environment-hazard-zone',[hazardCenterSource.x,baseY+.06*B,hazardCenterSource.z],[hazardHalf.x*2,.12*B,hazardHalf.z*2],mats.lava,{collide:false});
        hazardVisual.visibility=.68;
         hazardVisual.isPickable=false;
        environmentZones.push({id:'lava-hazard',label:'Damage Hazard',center:hazardCenter,half:hazardHalf,damage:8});
        sign('hazard',[-1.6*B,baseY+B*.5,-13*B],'Health / Hazard Test \u00b7 standing in the red strip causes damage');

        const context=()=>window.CINTERFORGE_RPG_MOVEMENT_CONTEXT;
        const playerPosition=()=>{
            const c=context();
            return c?.dummyAggregate?.transformNode?.getAbsolutePosition?.() || c?.dummyAggregate?.transformNode?.position || c?.character?.getAbsolutePosition?.() || c?.character?.position || null;
        };
        // Spawn from geometry, not from a historical magic Y. The old 2.2*B
        // center put the 22-unit player capsule roughly 30 units above the
        // ground. During world installation the movement controller could also
        // become airborne while the bootstrap body was still at y=100. The
        // result was exactly what it looked like in Safari: the world appeared
        // far below the player, then the follow camera disappeared with a
        // falling body. Ground the capsule on the authored regression floor and
        // reset the controller's transient vertical state when this world takes
        // ownership of the player.
        // The master names the *placement* `regression-ground`; the actual
        // collision mesh is its child `__external_asset_bounds__...`.  Looking
        // only at the mesh name made a successfully loaded master abort here,
        // before spawn/physics activation, leaving the player permanently
        // ANIMATED with worldPhysicsReady=false.  Resolve the authored placement
        // through the imported parent chain instead.
        const groundMesh=collisionProxies.find(mesh=>placementNameFor(mesh)==='regression-ground');
        if (!groundMesh) {
            throw new Error('[ifplayer-rpg] TestingGrounds/testing_grounds.gltf has no authored regression-ground collision proxy child');
        }
        // The authored regression-ground proxy is the collision contract. Resolve
        // its FINAL world bounds after all loader/handedness/Test transforms, then
        // create one identity BOX body from those bounds. The ground is a slab, so a
        // box is both exact for this contract and independent of triangle winding.
        groundMesh.computeWorldMatrix?.(true);
        const authoredGroundBounds=groundMesh.getBoundingInfo?.()?.boundingBox;
        if(!authoredGroundBounds){
            throw new Error('[ifplayer-rpg] Testing Grounds regression-ground proxy has no world bounds');
        }
        const groundMinimumWorld=authoredGroundBounds.minimumWorld.clone();
        const groundMaximumWorld=authoredGroundBounds.maximumWorld.clone();
        const groundSize=groundMaximumWorld.subtract(groundMinimumWorld);
        const groundCenter=groundMinimumWorld.add(groundMaximumWorld).scale(.5);
        if(groundSize.x<=0 || groundSize.y<=0 || groundSize.z<=0){
            throw new Error('[ifplayer-rpg] Testing Grounds regression-ground proxy has invalid world dimensions');
        }
        const groundPhysicsCarrier=BABYLON.MeshBuilder.CreateBox(
            'testing-grounds-authored-ground-physics',
            {width:groundSize.x,height:groundSize.y,depth:groundSize.z},
            scene
        );
        groundPhysicsCarrier.position.copyFrom(groundCenter);
        groundPhysicsCarrier.rotationQuaternion=BABYLON.Quaternion.Identity();
        groundPhysicsCarrier.scaling.copyFromFloats(1,1,1);
        groundPhysicsCarrier.visibility=0;
        groundPhysicsCarrier.isVisible=false;
        groundPhysicsCarrier.isPickable=false;
        groundPhysicsCarrier.metadata={regression:true,regressionStructure:true,testingGrounds:true,testingGroundsGroundCarrier:true};
        groundPhysicsCarrier.computeWorldMatrix?.(true);
        const groundAggregate=aggregate(groundPhysicsCarrier,{mass:0,friction:.92,restitution:0});
        if(!groundAggregate){
            throw new Error('[ifplayer-rpg] Testing Grounds regression-ground collider could not be created');
        }
        const worldGroundTopY=Number(groundMaximumWorld.y);
        const groundMin={x:Number(groundMinimumWorld.x),z:Number(groundMinimumWorld.z)};
        const groundMax={x:Number(groundMaximumWorld.x),z:Number(groundMaximumWorld.z)};
        trace?.('info','Testing Grounds world-space ground collider ready',{
            center:{x:groundCenter.x,y:groundCenter.y,z:groundCenter.z},
            size:{x:groundSize.x,y:groundSize.y,z:groundSize.z},
            topY:worldGroundTopY,
            source:String(groundMesh.name||'')
        });

        // Marker coordinates still use the master document's uniform authored scale.
        // Keep that scale explicit and descriptively named; it is not used to rebuild
        // collision geometry.
        const masterNodes=Array.isArray(imported?.document?.nodes)?imported.document.nodes:[];
        const masterScene=masterNodes.find(node=>node?.extras?.cinterforge?.role==='testing-grounds');
        if(!masterScene){
            throw new Error('[ifplayer-rpg] Testing Grounds master scene authoring contract is incomplete');
        }
        const masterSceneScale=Array.isArray(masterScene.scale)?masterScene.scale:[1,1,1];
        if(Math.abs(Number(masterSceneScale[0])-Number(masterSceneScale[1]))>1e-6 || Math.abs(Number(masterSceneScale[1])-Number(masterSceneScale[2]))>1e-6){
            throw new Error('[ifplayer-rpg] Testing Grounds scene root must use uniform scale');
        }
        const testingGroundsSceneScale=Number(masterSceneScale[1])||1;

        const movementAtSpawn=context();
        // Physics owns player dimensions. Do NOT derive them from hierarchy
        // bounds: the rendered humanoid is parented under the capsule carrier.
        // CIFRPGRuntime scales the complete player contract to the canonical
        // world-units-per-voxel scale before Testing Grounds is installed.
        const playerHalfHeight=Number(movementAtSpawn?.dummyAggregate?.physicsHalfHeight);
        const playerRadius=Number(movementAtSpawn?.dummyAggregate?.physicsRadius);
        if (!Number.isFinite(playerHalfHeight) || playerHalfHeight <= 0 ||
            !Number.isFinite(playerRadius) || playerRadius <= 0) {
            throw new Error('[ifplayer-rpg] Testing Grounds requires authoritative player physics dimensions');
        }
        const spawnClearance=.05;
        // Spawn and facing are authored in the master GLTF. Runtime consumes the
        // marker nodes; it does not own Testing Grounds placement coordinates.
        const authoredNodes=Array.isArray(imported?.document?.nodes)?imported.document.nodes:[];
        const authoredMarker=role=>authoredNodes.find(node=>node?.extras?.cinterforge?.role===role);
        const spawnMarker=authoredMarker('player-spawn');
        const lookMarker=authoredMarker('player-look-target');
        if(!spawnMarker || !Array.isArray(spawnMarker.translation) || spawnMarker.translation.length!==3)
            throw new Error('[ifplayer-rpg] Testing Grounds master has no authored player-spawn marker');
        if(!lookMarker || !Array.isArray(lookMarker.translation) || lookMarker.translation.length!==3)
            throw new Error('[ifplayer-rpg] Testing Grounds master has no authored player-look-target marker');
        // Markers use the same explicit master Y-up contract as the floor. glTF
        // source is right-handed, Babylon gameplay is left-handed, so only Z is
        // reflected. Y is never exchanged with Z and no loader-root rotation is
        // allowed into player physics.
        const authoredMarkerWorld=marker=>{
            const t=marker?.translation||[0,0,0];
            return sourcePoint(
                Number(t[0]||0)*testingGroundsSceneScale,
                Number(t[1]||0)*testingGroundsSceneScale,
                Number(t[2]||0)*testingGroundsSceneScale
            );
        };
        const spawnPlanar=authoredMarkerWorld(spawnMarker);
        const authoredLook=authoredMarkerWorld(lookMarker);
        const spawn=new BABYLON.Vector3(spawnPlanar.x,worldGroundTopY+playerHalfHeight+spawnClearance,spawnPlanar.z);
        // The authored look target names the castle. First-run Test mode faces
        // the castle directly. Once the player has moved, the persisted Test view
        // below takes precedence over this authored default.
        const facing=authoredLook.subtract(spawnPlanar);
        facing.y=0;
        if (facing.lengthSquared()<=1e-8) {
            throw new Error('[ifplayer-rpg] Testing Grounds spawn/look markers define no facing direction');
        }
        facing.normalize();

        const testViewWorldKey=String(typeof activeGameKey==='function'?activeGameKey():(window.CINTERFORGE_IF_SELECTED_STORY||window.CINTERFORGE_IF_ACTIVE_GAME||'world')).trim()||'world';
        const testViewStorageKey=`cinterforge.ifplayer.test-view.v2:${testViewWorldKey}`;
        const readSavedTestView=()=>{
            try {
                const value=JSON.parse(localStorage.getItem(testViewStorageKey)||'null');
                const position=value?.playerPosition;
                const cameraPosition=value?.cameraPosition;
                const cameraTarget=value?.cameraTarget;
                const finiteVector=vector=>Array.isArray(vector)&&vector.length===3&&vector.every(Number.isFinite);
                if (!finiteVector(position)||!finiteVector(cameraPosition)||!finiteVector(cameraTarget)) {
                    return null;
                }
                return {position,cameraPosition,cameraTarget,flying:value?.flying===true,firstPerson:value?.firstPerson===true};
            } catch (_) {
                return null;
            }
        };
        const writeSavedTestView=c=>{
            const player=c?.dummyAggregate?.transformNode?.position;
            const camera=c?.sourceCamera;
            const target=camera?.getTarget?.();
            if (!player||!camera?.position||!target) {
                return;
            }
            const values=[player.x,player.y,player.z,camera.position.x,camera.position.y,camera.position.z,target.x,target.y,target.z];
            if (!values.every(Number.isFinite)) {
                return;
            }
            try {
                const view={
                    playerPosition:[player.x,player.y,player.z],
                    cameraPosition:[camera.position.x,camera.position.y,camera.position.z],
                    cameraTarget:[target.x,target.y,target.z],
                    flying:window.CIFPlayerInput?.IsRPGFlying?.()===true,
                    firstPerson:window.CIFPlayerInput?.IsRPGFirstPerson?.()===true
                };
                // The Test world itself is the Cloudflare product produced by Build.
                // View pose is UI/session preference only, so keep it in this browser;
                // never make a machine-side file another authority for cloud Test.
                localStorage.setItem(testViewStorageKey,JSON.stringify(view));
                trace?.('info','Test view state persisted',{
                    key:testViewStorageKey,
                    playerPosition:view.playerPosition,
                    cameraPosition:view.cameraPosition,
                    cameraTarget:view.cameraTarget,
                    flying:view.flying,
                    firstPerson:view.firstPerson
                });
            } catch (_) {
            }
        };
        // The additive Testing Grounds fixture is not the Test session authority.
        // In the one-live-world Project runtime, CIFMapRuntime owns the durable Test
        // view checkpoint. Never let this fixture load or save a second camera/player
        // state during bootstrap, because that can overwrite the authored-world Test
        // view before the user ever enters Test.
        const ownsStandaloneTestView = additive !== true;
        const savedTestView = ownsStandaloneTestView ? readSavedTestView() : null;
        let durableFirstPerson=savedTestView ? savedTestView.firstPerson===true : true;
        trace?.('info','Test view state loaded',{
            key:testViewStorageKey,
            found:!!savedTestView,
            playerPosition:savedTestView?.position||null,
            cameraPosition:savedTestView?.cameraPosition||null,
            cameraTarget:savedTestView?.cameraTarget||null,
            flying:savedTestView?.flying===true,
            firstPerson:savedTestView?.firstPerson===true
        });

        // View persistence is a 500 ms debounce, not a 500 ms save loop.
        // While the player/camera is moving we only keep restarting the debounce.
        // A write happens after the complete pose has remained unchanged for 500 ms,
        // with Dispose() still forcing the final pose synchronously.
        let testViewPersistenceTimeout=0;
        let observedTestViewSignature='';
        const currentTestViewSignature=()=>{
            const c=context();
            const player=c?.dummyAggregate?.transformNode?.position;
            const camera=c?.sourceCamera;
            const target=camera?.getTarget?.();
            if (!player||!camera?.position||!target) {
                return '';
            }
            const values=[
                player.x,player.y,player.z,
                camera.position.x,camera.position.y,camera.position.z,
                target.x,target.y,target.z,
                window.CIFPlayerInput?.IsRPGFlying?.()===true,
                window.CIFPlayerInput?.IsRPGFirstPerson?.()===true
            ];
            return JSON.stringify(values);
        };
        const scheduleTestViewPersistence=()=>{
            const signature=currentTestViewSignature();
            if (!signature||signature===observedTestViewSignature) {
                return;
            }
            observedTestViewSignature=signature;
            if (testViewPersistenceTimeout) {
                window.clearTimeout(testViewPersistenceTimeout);
            }
            testViewPersistenceTimeout=window.setTimeout(()=>{
                testViewPersistenceTimeout=0;
                if (ownsStandaloneTestView) writeSavedTestView(context());
            },500);
        };
        const flightChanged=()=>{
            scheduleTestViewPersistence();
        };
        window.addEventListener('cinterforge-rpg-flight-changed',flightChanged);

        const resetMovementGroundState=c=>{
            if (!c) {
                return;
            }
            c.airborne=false;
            c.groundStickApplied=false;
            c.noGroundBeforeMs=0;
            c.ladderDetached=false;
        };
        const placePlayerAtSpawn=c=>{
            const savedPosition=savedTestView?.position;
            const playerStart=savedPosition
                ? new BABYLON.Vector3(savedPosition[0],savedPosition[1],savedPosition[2])
                : spawn;
            c.dummyAggregate.fallRecoveryEnabled=false;
            c.dummyAggregate.jumpToPosition?.(playerStart.x,playerStart.y,playerStart.z);
            c.dummyAggregate.transformNode.position.copyFrom(playerStart);
            c.dummyAggregate.transformNode.rotationQuaternion=BABYLON.Quaternion.Identity();
            c.dummyAggregate.transformNode.rotation?.copyFromFloats?.(0,0,0);
            c.dummyAggregate.transformNode.scaling?.copyFromFloats?.(1,1,1);
            c.dummyAggregate.transformNode.computeWorldMatrix?.(true);
            // While Test is loading the player body is deliberately ANIMATED. The
            // Babylon transform alone is not enough: Havok still owns a cached body
            // transform, and switching the body back to DYNAMIC can immediately
            // copy that stale transform over the restored player pose. Keep both
            // sides of the held body at the same saved position before activation.
            c.dummyAggregate.body?.setTargetTransform?.(
                playerStart,
                BABYLON.Quaternion.Identity()
            );
            c.dummyAggregate.body?.setLinearVelocity?.(BABYLON.Vector3.Zero());
            c.dummyAggregate.body?.setAngularVelocity?.(BABYLON.Vector3.Zero());
            resetMovementGroundState(c);
        };

        let teleportLogged=false;
        const teleportPlayer=()=>{
            const c=context();
             if (!c?.dummyAggregate?.transformNode) {
                 return false;
             }
            try{
                placePlayerAtSpawn(c);
                // resetToSpawn belongs to the active world. Replace the original
                // bootstrap closure so death/fall recovery cannot send the player
                // back to the removed OpenRPG test-world coordinates.
                c.dummyAggregate.resetToSpawn=()=>placePlayerAtSpawn(c);
                if(c.sourceCamera){
                    // Camera orientation comes from the master GLTF's spawn -> look
                    // target direction. Keep the normal gameplay camera radius, but
                    // put it upright behind the player so the first view faces the
                    // authored holographic projector instead of inheriting the OWB
                    // bootstrap camera's arbitrary angle.
                    const radius=Math.max(3,Number(c.sourceCamera.defaultRadius)||8);
                    const defaultCameraTarget=spawn.add(new BABYLON.Vector3(0,Math.max(.6,playerHalfHeight*.35),0));
                    // Put the chase camera behind the player relative to the authored
                    // spawn -> castle direction, so looking through the player faces
                    // the authored castle target.
                    const defaultCameraPosition=defaultCameraTarget.subtract(facing.scale(radius));
                    defaultCameraPosition.y+=Math.max(1.5,radius*.28);
                    const cameraTarget=savedTestView
                        ? new BABYLON.Vector3(...savedTestView.cameraTarget)
                        : defaultCameraTarget;
                    const cameraPosition=savedTestView
                        ? new BABYLON.Vector3(...savedTestView.cameraPosition)
                        : defaultCameraPosition;
                    c.sourceCamera.upVector?.copyFromFloats?.(0,1,0);
                    c.sourceCamera.setTarget?.(cameraTarget);
                    if (typeof c.sourceCamera.setPosition==='function') {
                        c.sourceCamera.setPosition(cameraPosition);
                    }
                    else c.sourceCamera.position.copyFrom(cameraPosition);
                    c.sourceCamera.getViewMatrix?.(true);
                    if (c.sourceCamera.getScene?.()?.activeCamera!==c.sourceCamera) {
                        c.sourceCamera.getScene().activeCamera=c.sourceCamera;
                    }
                }
                const restoredFlying=savedTestView?.flying===true;
                durableFirstPerson=savedTestView ? savedTestView.firstPerson===true : true;
                window.CIFPlayerInput?.SetRPGFlying?.(restoredFlying);
                window.CIFPlayerInput?.SetRPGFirstPerson?.(durableFirstPerson);
                if (savedTestView) {
                    // Camera position/target are persisted exactly, but the gameplay
                    // camera rig is driven by lookYaw/lookPitch every frame. Restore
                    // those authoritative angles from the saved view vector too, or
                    // the first camera-rig update replaces the saved direction.
                    const savedCameraPosition=new BABYLON.Vector3(...savedTestView.cameraPosition);
                    const savedCameraTarget=new BABYLON.Vector3(...savedTestView.cameraTarget);
                    const savedLook=savedCameraTarget.subtract(savedCameraPosition);
                    if (savedLook.lengthSquared()>1e-8) {
                        savedLook.normalize();
                        const restoredYaw=Math.atan2(savedLook.x,savedLook.z);
                        const restoredPitch=Math.atan2(savedLook.y,Math.max(1e-8,Math.hypot(savedLook.x,savedLook.z)));
                        window.CIFPlayerInput?.SetRPGLookDirection?.(restoredYaw,restoredPitch);
                    }
                }
                trace?.('info','Test view state requested',{
                    flying:restoredFlying,
                    firstPerson:durableFirstPerson,
                    inputFlying:window.CIFPlayerInput?.IsRPGFlying?.()===true,
                    defaultPerspective:!savedTestView ? 'first-person' : null
                });
                if(!teleportLogged){
                    teleportLogged=true;
                    trace?.('info','Testing Grounds authored spawn/facing applied',{groundTopY:worldGroundTopY,playerHalfHeight,spawnClearance,spawnMarker:String(spawnMarker.name||''),lookMarker:String(lookMarker.name||''),facing:{x:facing.x,y:facing.y,z:facing.z},spawn:{x:spawn.x,y:spawn.y,z:spawn.z},player:{x:c.dummyAggregate.transformNode.position.x,y:c.dummyAggregate.transformNode.position.y,z:c.dummyAggregate.transformNode.position.z},cameraPosition:c.sourceCamera?.position?{x:c.sourceCamera.position.x,y:c.sourceCamera.position.y,z:c.sourceCamera.position.z}:null,cameraTarget:c.sourceCamera?.getTarget?.()?{x:c.sourceCamera.getTarget().x,y:c.sourceCamera.getTarget().y,z:c.sourceCamera.getTarget().z}:null,cameraRadius:Number(c.sourceCamera?.radius||0),cameraAlpha:Number(c.sourceCamera?.alpha||0),cameraBeta:Number(c.sourceCamera?.beta||0)});

                    // Inspect the first frame after the final spawn/camera state.
                    // Earlier diagnostics occurred while the regression world was
                    // still loading, so they could not distinguish WebGL/culling
                    // from a CSS compositing failure in the host.
                    let postSpawnObserver=null;
                    postSpawnObserver=scene.onAfterRenderObservable.add(()=>{
                        try{
                            scene.onAfterRenderObservable.remove(postSpawnObserver);
                            const canvas=scene.getEngine?.()?.getRenderingCanvas?.();
                            const style=canvas?window.getComputedStyle?.(canvas):null;
                            const rect=canvas?.getBoundingClientRect?.();
                            const active=scene.getActiveMeshes?.()?.data || scene._activeMeshes?.data || [];
                            const structural=structuralMeshes.filter(mesh=>mesh && !mesh.isDisposed?.());
                            let inFrustum=0, visible=0, ready=0;
                            for(const mesh of structural){
                                try{if(mesh.isEnabled?.()!==false && mesh.isVisible!==false && Number(mesh.visibility??1)>0) visible+=1;
                                    } catch (_) {
                                    }
                                try{if(mesh.isReady?.(true)!==false) ready+=1;
                                } catch (_) {
                                }
                                try{if(mesh.isInFrustum?.(scene._frustumPlanes)!==false) inFrustum+=1;
                                } catch (_) {
                                }
                            }
                            trace?.('info','Regression post-spawn rendered frame',{
                                renderId:Number(scene.getRenderId?.()||0),
                                sceneReady:!!scene.isReady?.(),
                                meshCount:Number(scene.meshes?.length||0),
                                activeMeshCount:Number(active?.length||0),
                                structuralMeshCount:structural.length,
                                structuralVisible:visible,
                                structuralReady:ready,
                                structuralInFrustum:inFrustum,
                                cameraPosition:c.sourceCamera?.position?{x:c.sourceCamera.position.x,y:c.sourceCamera.position.y,z:c.sourceCamera.position.z}:null,
                                cameraTarget:c.sourceCamera?.getTarget?.()?{x:c.sourceCamera.getTarget().x,y:c.sourceCamera.getTarget().y,z:c.sourceCamera.getTarget().z}:null,
                                canvas:canvas?{width:Number(canvas.width||0),height:Number(canvas.height||0),clientWidth:Number(canvas.clientWidth||0),clientHeight:Number(canvas.clientHeight||0),display:String(style?.display||''),visibility:String(style?.visibility||''),opacity:String(style?.opacity||''),filter:String(style?.filter||''),rect:rect?{x:rect.x,y:rect.y,width:rect.width,height:rect.height}:null}:null,
                            });
                        }catch(error){trace?.('warn','Regression post-spawn diagnostic failed',{error:String(error?.stack||error?.message||error)});
                            }
                    });
                }
                return true;
            }catch(error){trace?.('warn','Regression player spawn failed',{error:String(error?.stack||error?.message||error)});
                return false;
                }
        };
        // The entire Testing Grounds master and all replacement GLBs have now
        // completed LoadSceneAsync, and the authored static ground collider exists.
        // Havok itself keeps stepping so those static bodies are registered, but
        // the player remains ANIMATED/kinematic until CIFPlayerRPG has installed
        // the additive story world and explicitly calls ActivatePhysics().
        if (managePlayerPhysics) {
            if(movementAtSpawn?.dummyAggregate?.worldPhysicsReady!==false)
                throw new Error('[ifplayer-rpg] Testing Grounds player physics released before world load completed');
            if(!teleportPlayer())
                throw new Error('[ifplayer-rpg] Testing Grounds could not place player at authored spawn while physics was held');
        } else {
            trace?.('info','Testing Grounds attached to shared CIFWorld physics',{worldPhysicsReady:movementAtSpawn?.dummyAggregate?.worldPhysicsReady===true});
        }
        const teleportObserver=null;
        const activatePhysics=()=>{
            if (!managePlayerPhysics) {
                trace?.('info','Testing Grounds player-physics activation skipped; shared CIFWorld owns player physics');
                return;
            }
            const c=context();
            if (!c?.dummyAggregate?.body) {
                throw new Error('[ifplayer-rpg] Testing Grounds cannot activate physics without player body');
            }
            // Finalize the player only after the complete master and static ground
            // collider exist. The authored ground top is the authority for feet Y.
            placePlayerAtSpawn(c);
            c.dummyAggregate.physicsHalfHeight=playerHalfHeight;
            c.dummyAggregate.physicsRadius=playerRadius;
            c.dummyAggregate.body.setMotionType?.(BABYLON.PhysicsMotionType.DYNAMIC);
            c.dummyAggregate.body.setGravityFactor?.(0); // CIPlayerMovement owns vertical integration.
            c.dummyAggregate.body.setLinearVelocity?.(BABYLON.Vector3.Zero());
            c.dummyAggregate.body.setAngularVelocity?.(BABYLON.Vector3.Zero());
            c.dummyAggregate.worldPhysicsReady=true;
            c.dummyAggregate.fallRecoveryEnabled=true;
            // Do not revoke locomotion from an asynchronous two-frame Y check.
            // That check used the visual transform's delayed sync and was freezing
            // a valid Havok body back into ANIMATED mode. Ground support is handled
            // continuously by CIPlayerMovement against the authored collider.
            trace?.('info','Testing Grounds player physics activated after complete scene load',{
                ground:String(groundMesh.name||''),groundTopY:worldGroundTopY,groundThickness:Number(groundSize.y),
                spawn:{x:spawn.x,y:spawn.y,z:spawn.z},playerHalfHeight,
                motionType:'DYNAMIC',worldPhysicsReady:true
            });
        };

        const rebuildDoorPhysics=door=>{ try{door.aggregate?.dispose?.();
            }catch(_){} door.aggregate=aggregate(door.mesh)||null;
            };
        const toggleDoor=mesh=>{
            const door=doors.find(d=>d.mesh===mesh);
             if (!door) {
                 return false;
             }
            door.open=!door.open;
            // Rotate around the left edge rather than spinning through the middle
            // of the doorway. Keep the mesh itself as the physics/picking object.
            if(door.open){
                const angle=110*Math.PI/180, half=door.width*.5;
                const closedYaw=Number(door.closedYaw)||0;
                const closedTangent=new BABYLON.Vector3(Math.cos(closedYaw),0,-Math.sin(closedYaw));
                const hinge=door.closedPosition.subtract(closedTangent.scale(half));
                const openYaw=closedYaw+angle;
                const openTangent=new BABYLON.Vector3(Math.cos(openYaw),0,-Math.sin(openYaw));
                door.mesh.rotation.y=openYaw;
                door.mesh.position.copyFrom(hinge.add(openTangent.scale(half)));
            }else{
                door.mesh.rotation.y=Number(door.closedYaw)||0;
                door.mesh.position.copyFrom(door.closedPosition);
            }
            door.mesh.computeWorldMatrix?.(true);
             rebuildDoorPhysics(door);
            window.CIFPlayerRPG?.SetStatus?.(`Build \u00b7 Door ${door.open?'opened':'closed'}`);
            return true;
        };
        const spawnDroppedItem=(item,{throwFromView=false}={})=>{
            const p=playerPosition(), c=context();
             if (!p||!item) {
                 return false;
             }
            let fwd=c?.sourceCamera?.getFrontPosition?.(1)?.subtract?.(c.sourceCamera.position) || new BABYLON.Vector3(0,0,1);
            if (!throwFromView) {
                fwd.y=0;
            }
            if (fwd.lengthSquared()>1e-6) {
                fwd.normalize();
            }
            const pos=p.add(fwd.scale(throwFromView?1.25*B:1.7*B));
             pos.y+=throwFromView?.65*B:1.0*B;
            const mesh=BABYLON.MeshBuilder.CreateBox(`dropped-${item.kind}-${Date.now()}`,{size:B*.42*worldSpaceAdapter.uniformScale},scene);
            mesh.parent=runtimeFixtureRoot;
                mesh.position.copyFrom(pos);
                mesh.material=mats[item.kind]||mats.marker;
                mesh.isPickable=true;
            mesh.metadata={regression:true,pickupKind:item.kind,pickupId:`drop-${Date.now()}`};
            const rec={mesh,kind:item.kind,id:mesh.metadata.pickupId,baseY:pos.y,phase:0,pickupCooldownUntil:performance.now()+1200,aggregate:null};
                pickups.push(rec);
            try{
                if(BABYLON.PhysicsAggregate&&BABYLON.PhysicsShapeType){
                    const a=new BABYLON.PhysicsAggregate(mesh,BABYLON.PhysicsShapeType.BOX,{mass:.25,friction:.7,restitution:.05},scene);
                        physics.push(a);
                        rec.aggregate=a;
                    const velocity=throwFromView?fwd.scale(B*1.65):fwd.scale(10).add(new BABYLON.Vector3(0,7,0));
                    a.body?.setLinearVelocity?.(velocity);
                }
            } catch (_) {
            }
            return true;
        };
        const throwItem=item=>spawnDroppedItem(item,{throwFromView:true});
        const placeItem=(item,target)=>{
            if (!item||!target?.hit||!target.pickedPoint) {
                return false;
            }
            let normal=null;
             try{normal=target.getNormal?.(true);
            } catch (_) {
            }
            normal=normal||new BABYLON.Vector3(0,1,0);

            // Inventory pickups are test items, not Minecraft-sized building
            // blocks.  The previous implementation expanded every held item to
            // ~one full regression block (18.53 world units) and immediately
            // gave it static collision.  A close placement could therefore
            // overlap the player and trap them inside a giant cube.
            const itemSize=B*.34*worldSpaceAdapter.uniformScale;
            const point=target.pickedPoint.add(normal.scale(itemSize*.62));
            const player=playerPosition();
            if (player && BABYLON.Vector3.Distance(player,point)<B*.90) {
                return false;
            }

            const mesh=BABYLON.MeshBuilder.CreateBox(`placed-${item.kind}-${placedBlocks.length+1}`,{size:itemSize},scene);
            mesh.parent=runtimeFixtureRoot;
            mesh.position.copyFrom(point);
            mesh.material=mats[item.kind]||mats.marker;
            mesh.isPickable=true;
            mesh.metadata={regression:true,regressionPlaced:true,itemKind:item.kind,displayName:String(item.kind||'Item')};
            // Generic held items are deliberately non-colliding. Explicit block
            // inventory types can opt into block collision later without making
            // keys/books/apples/etc. into player-stopping geometry.
            placedBlocks.push(mesh);
            return true;
        };
        const attackTarget=target=>{
            const mesh=target?.pickedMesh;
            if (!mesh?.metadata?.regressionPlaced) {
                return false;
            }
            const kind=String(mesh.metadata.itemKind||mesh.metadata.displayName||'item');
            const dropPosition=mesh.getAbsolutePosition?.().clone?.()||mesh.position?.clone?.();
            const i=placedBlocks.indexOf(mesh);
            if (i>=0) {
                placedBlocks.splice(i,1);
            }
            try{mesh.physicsBody?.dispose?.();
            }catch(_){} try{mesh.dispose();
            } catch (_) {
            }
            if (!dropPosition) {
                return true;
            }
            const drop=BABYLON.MeshBuilder.CreateBox(`dropped-${kind}-${Date.now()}`,{size:B*.42*worldSpaceAdapter.uniformScale},scene);
            drop.parent=runtimeFixtureRoot;
                drop.position.copyFrom(dropPosition);
                drop.position.y+=B*.18*worldSpaceAdapter.uniformScale;
                drop.material=mats[kind]||mats.marker;
                drop.isPickable=true;
            drop.metadata={regression:true,pickupKind:kind,pickupId:`break-${Date.now()}`};
            const rec={mesh:drop,kind,id:drop.metadata.pickupId,baseY:drop.position.y,phase:0,pickupCooldownUntil:performance.now()+500,aggregate:null};
            pickups.push(rec);
            try{
                if(BABYLON.PhysicsAggregate&&BABYLON.PhysicsShapeType){
                    const a=new BABYLON.PhysicsAggregate(drop,BABYLON.PhysicsShapeType.BOX,{mass:.20,friction:.7,restitution:.08},scene);
                    physics.push(a);
                    rec.aggregate=a;
                    a.body?.setLinearVelocity?.(new BABYLON.Vector3(0,B*.32,0));
                }
            } catch (_) {
            }
            window.CIFPlayerRPG?.SetStatus?.(`Build \u00b7 ${kind} dropped`);
            return true;
        };

        let world=null;
        let lastHazardDamageAt=0;
        const updateObserver=scene.onBeforeRenderObservable.add(()=>{
            if (window.CINTERFORGE_RPG_SIMULATION_PAUSED === true) {
                return;
            }
            const now=performance.now(), p=playerPosition();
            if(p && now-lastHazardDamageAt>=900){
                const hazard=environmentZones.find(zone=>Number(zone.damage)>0 && Math.abs(p.x-zone.center.x)<=zone.half.x && Math.abs(p.y-zone.center.y)<=zone.half.y && Math.abs(p.z-zone.center.z)<=zone.half.z);
                if(hazard){
                    const heroHealth=context()?.character?.health || window.CIFPlayerRPG?.OpenRPGPlayer?.()?.health;
                    if(heroHealth?.takeDamage){ heroHealth.takeDamage(Number(hazard.damage)||1);
                        lastHazardDamageAt=now;
                        window.CIFPlayerRPG?.SetStatus?.(`Health \u00b7 ${hazard.label} \u00b7 ${Math.max(0,Math.round(heroHealth.health||0))}/${Math.max(0,Math.round(heroHealth.maxHealth||0))}`);
                        }
                }
            }
            for(const item of pickups){
                if (!item.mesh || item.mesh.isDisposed?.()) {
                    continue;
                }
                if(!item.aggregate){ item.mesh.rotation.y+=.018;
                    item.mesh.position.y=item.baseY+Math.sin(now*.003+item.phase)*B*.13*worldSpaceAdapter.uniformScale;
                    }
                if(p && now>=item.pickupCooldownUntil && BABYLON.Vector3.Distance(p,item.mesh.getAbsolutePosition())<1.15*B){
                    if(window.CIPlayerInventory?.Pickup?.({kind:item.kind,id:item.id})){
                        try{item.aggregate?.dispose?.();
                        }catch(_){} item.mesh.dispose();
                    }
                }
            }
        });

        // Poll only to notice pose changes. Actual localStorage writes are debounced
        // until the pose has been stable for 500 ms.
        observedTestViewSignature=currentTestViewSignature();
        const testViewPersistenceWatcher=window.setInterval(scheduleTestViewPersistence,100);

        // Creative GLTF placement edits are project-source edits, not WorldData edits.
        // Debounce them directly to the local TestingGrounds GLTF after two seconds
        // of inactivity. Save World and its dirty indicator are deliberately not
        // involved; the normal Build/publish path can carry this authored file later.
        let creativeAssetSaveTimeout=0;
        let creativeAssetSaveVersion=0;
        const saveCreativeAssetDocuments=async version=>{
            const dirtyDocuments=window.CINTERFORGE_RPG_DIRTY_GLTF_DOCUMENTS;
            if (!(dirtyDocuments instanceof Map) || dirtyDocuments.size===0) {
                return;
            }
            const pending=[...dirtyDocuments.entries()];
            for (const [relativePath,document] of pending) {
                const portablePath=String(relativePath||'').replace(/^\/+/, '');
                await CIFRuntime.assetCommand({
                    operation:'testing-grounds-gltf-save',
                    path:portablePath,
                    document
                });
            }
            if (version===creativeAssetSaveVersion) {
                for (const [relativePath] of pending) {
                    dirtyDocuments.delete(relativePath);
                }
            }
            console.info('[ifplayer-rpg] Creative asset transforms autosaved to local project source',{
                saved:pending.length,
                version
            });
        };
        const scheduleCreativeAssetSave=()=>{
            creativeAssetSaveVersion++;
            const version=creativeAssetSaveVersion;
            if (creativeAssetSaveTimeout) {
                window.clearTimeout(creativeAssetSaveTimeout);
            }
            creativeAssetSaveTimeout=window.setTimeout(()=>{
                creativeAssetSaveTimeout=0;
                saveCreativeAssetDocuments(version).catch(error=>{
                    console.error('[ifplayer-rpg] Creative asset transform autosave failed',error);
                });
            },2000);
        };

        world={scene,manager,root,spec,physics,pickups,doors,placedBlocks,combatTargets,environmentZones,structuralMeshes,ladders,updateObserver,teleportObserver,
            loadedWorldAttachmentAnchor,
            loadedWorldGroundAnchor,
            testingGroundBounds:{
                min:{x:groundMin.x,y:worldGroundTopY,z:groundMin.z},
                max:{x:groundMax.x,y:worldGroundTopY,z:groundMax.z},
                topY:worldGroundTopY
            },
            SetSimulationActive(active) {
                const enabled = active === true;
                const physicsMotionType = BABYLON.PhysicsMotionType;
                for (const aggregate of physics) {
                    const body = aggregate?.body || null;
                    if (!body || !physicsMotionType) {
                        continue;
                    }
                    const mass = Number(aggregate?._options?.mass ?? aggregate?.options?.mass ?? 0);
                    if (!enabled) {
                        body.setLinearVelocity?.(BABYLON.Vector3.Zero());
                        body.setAngularVelocity?.(BABYLON.Vector3.Zero());
                        if (mass > 0) {
                            body.__cinterforgeWasDynamic = true;
                            body.setMotionType?.(physicsMotionType.STATIC);
                        }
                    } else if (body.__cinterforgeWasDynamic === true) {
                        body.setMotionType?.(physicsMotionType.DYNAMIC);
                    }
                }
            },
            ActivatePhysics:activatePhysics, ToggleDoor:toggleDoor, SpawnDroppedItem:spawnDroppedItem, ThrowItem:throwItem, PlaceItem:placeItem, AttackTarget:attackTarget,
            GetGroundSupport(position,halfHeight,maxGap=2.0){
                if (!position) {
                    return null;
                }
                const hh=Math.max(.01,Number(halfHeight)||0);
                const gap=Math.max(.05,Number(maxGap)||2.0);
                // The master GLTF's grass floor is the authoritative support
                // surface. Test its authored world bounds directly so rendering
                // visibility/pickability of the hidden placeholder cannot make a
                // perfectly valid Havok floor appear absent to movement logic.
                const px=Number(position.x),py=Number(position.y),pz=Number(position.z);
                const bottom=py-hh;
                if(Number.isFinite(px)&&Number.isFinite(py)&&Number.isFinite(pz) &&
                   px>=groundMin.x&&px<=groundMax.x&&pz>=groundMin.z&&pz<=groundMax.z &&
                   bottom>=worldGroundTopY-gap&&bottom<=worldGroundTopY+gap){
                    return {supported:true,distance:py-worldGroundTopY,surfaceY:worldGroundTopY,mesh:String(groundMesh.name||'')};
                }
                // Replacement assets deliberately do NOT use an AABB-top support
                // shortcut.  A Blockified asset can contain steps, holes and different
                // elevations inside one hierarchy bound.  Support must come from the
                // exact collision triangles built from its final visible geometry.

                // Probe remaining runtime colliders from the capsule center straight
                // down through its lower hemisphere plus a small step allowance.
                const ray=new BABYLON.Ray(new BABYLON.Vector3(Number(position.x)||0,Number(position.y)||0,Number(position.z)||0),new BABYLON.Vector3(0,-1,0),hh+gap);
                let hit=null;
                try{
                    hit=scene.pickWithRay(ray,mesh=>!!mesh?.metadata?.regressionCollidable,false);
                }catch(_){ return null;
                 }
                if (!hit?.hit || !hit.pickedPoint) {
                    return {supported:false,distance:null,surfaceY:null,mesh:null};
                }
                const distance=Number(hit.distance);
                const surfaceY=Number(hit.pickedPoint.y);
                return {
                    supported:Number.isFinite(distance) && distance<=hh+gap,
                    distance:Number.isFinite(distance)?distance:null,
                    surfaceY:Number.isFinite(surfaceY)?surfaceY:null,
                    mesh:String(hit.pickedMesh?.name||''),
                };
            },
            GetEnvironmentState(position){
                if (!position) {
                    return null;
                }
                for(const zone of environmentZones){
                    const c=zone.center,h=zone.half;
                    if(Math.abs(position.x-c.x)<=h.x && Math.abs(position.y-c.y)<=h.y && Math.abs(position.z-c.z)<=h.z)
                        return {id:zone.id,label:zone.label,current:zone.current,damage:zone.damage||0};
                }
                return null;
            },
            GetClimbState(position){
                if (!position) {
                    return null;
                }
                for (const ladder of ladders) {
                    const dx=Number(position.x)-ladder.x;
                    const dz=Number(position.z)-ladder.z;
                    const lateralDistance=dx*ladder.lateralAxis.x+dz*ladder.lateralAxis.z;
                    const normalDistance=dx*ladder.normalAxis.x+dz*ladder.normalAxis.z;
                    const inside=Math.abs(lateralDistance)<=ladder.halfWidth &&
                        Math.abs(normalDistance)<=ladder.halfDepth &&
                        position.y>=ladder.minY && position.y<=ladder.maxY;
                    if (inside) {
                        return {
                            active:true,
                            id:ladder.id,
                            attachedTo:ladder.attachedTo,
                            style:ladder.style,
                            x:ladder.x,
                            z:ladder.z,
                            minY:ladder.minY,
                            maxY:ladder.maxY,
                            bottomDetachY:ladder.bottomDetachY,
                            lateralAxis:{x:ladder.lateralAxis.x,z:ladder.lateralAxis.z},
                            normalAxis:{x:ladder.normalAxis.x,z:ladder.normalAxis.z},
                            normalDistance
                        };
                    }
                }
                return null;
            },
            UseTarget(target){
                const mesh=target?.pickedMesh;
                if (mesh?.metadata?.regressionDoor) {
                    return toggleDoor(mesh);
                }
                const point=target?.pickedPoint;
                if (!point) {
                    return false;
                }
                // If the facade wins the pick by a tiny coplanar amount, accept
                // the nearest visible door only when the crosshair point is close
                // to that doorway. This is intentionally local, not a global
                // nearest-door fallback.
                let best=null,bestDistance=Infinity;
                for(const door of doors){
                    // Once open the slab has swung away from the opening, but
                    // the doorway itself is still what the player is using.
                    // Measure against both the live slab and its closed doorway
                    // center so Shift can reliably close it from either side.
                    const live=door.mesh.getAbsolutePosition?.()||door.mesh.position;
                    const d=Math.min(BABYLON.Vector3.Distance(point,live),BABYLON.Vector3.Distance(point,door.closedPosition));
                    if(d<bestDistance){best=door;
                    bestDistance=d;
                    }
                }
                return best && bestDistance<=1.35*B ? toggleDoor(best.mesh) : false;
            },
            ClearCreativeAssetHover() {
                if (this.creativeAssetHoverPlacement && this.creativeAssetHoverPlacement !== this.creativeAssetSelectionPlacement) {
                    for (const child of this.creativeAssetHoverPlacement.getChildMeshes?.(false) || []) {
                        child.showBoundingBox = false;
                    }
                }
                this.creativeAssetHoverPlacement = null;
            },
            AssetPlacementForMesh(mesh) {
                let node = mesh || null;
                while (node) {
                    if (node.metadata?.cinterforgeAssetObject === true) {
                        return node;
                    }
                    node = node.parent || null;
                }
                return null;
            },
            IsCreativeSelectableAsset(placement) {
                if (!placement?.metadata?.cinterforgeAssetObject) {
                    return false;
                }

                const authoredDocument = placement.metadata.cinterforgeMasterDocument;
                const authoredNodeIndex = Number(placement.metadata.cinterforgeMasterNodeIndex);
                const authoredNode = authoredDocument?.nodes?.[authoredNodeIndex];
                const authoredRole = String(authoredNode?.extras?.cinterforge?.role || '').trim().toLowerCase();
                if (authoredRole === 'ground' || authoredRole === 'sky') {
                    return false;
                }

                // Ground and sky can also be ordinary replacement assets without a
                // semantic role. Treat their authored identity as environment, not
                // selectable scene objects. Clicking either surface therefore clears
                // the current selection instead of selecting the world shell.
                const identity = [
                    placement.name,
                    placement.metadata.cinterforgeAssetName,
                    placement.metadata.cinterforgeAssetPath
                ].map(value => String(value || '').toLowerCase()).join(' ');
                const identityTokens = identity.split(/[^a-z0-9]+/).filter(Boolean);
                return !identityTokens.includes('ground') && !identityTokens.includes('sky');
            },
            UpdateCreativeAssetHover(clientX, clientY) {
                const canvas = scene.getEngine?.()?.getRenderingCanvas?.();
                const camera = scene.activeCamera;
                const rect = canvas?.getBoundingClientRect?.();
                if (!canvas || !camera || !rect) {
                    this.ClearCreativeAssetHover();
                    return null;
                }
                const x = Number(clientX) - rect.left;
                const y = Number(clientY) - rect.top;
                if (!Number.isFinite(x) || !Number.isFinite(y)) {
                    this.ClearCreativeAssetHover();
                    return null;
                }
                const pick = scene.pick(
                    x,
                    y,
                    candidate => {
                        const placement = this.AssetPlacementForMesh(candidate);
                        return !!placement && this.IsCreativeSelectableAsset(placement);
                    },
                    false,
                    camera
                );
                const placement = pick?.hit ? this.AssetPlacementForMesh(pick.pickedMesh) : null;
                if (placement === this.creativeAssetHoverPlacement) {
                    return placement;
                }
                this.ClearCreativeAssetHover();
                this.creativeAssetHoverPlacement = placement;
                if (placement) {
                    for (const child of placement.getChildMeshes?.(false) || []) {
                        if (child.visibility !== 0) {
                            child.showBoundingBox = true;
                        }
                    }
                }
                return placement;
            },
            CreativeAssetKey(placement) {
                return String(placement?.metadata?.cinterforgeMasterNodeIndex ?? placement?.metadata?.cinterforgeAssetPath ?? placement?.metadata?.cinterforgeAssetName ?? placement?.name ?? '');
            },
            CreativeAssetInspectorRows() {
                const rows = [], seen = new Set();
                for (const node of this.scene?.transformNodes || []) {
                    if (node?.metadata?.cinterforgeAssetObject !== true || !this.IsCreativeSelectableAsset(node)) continue;
                    const key = this.CreativeAssetKey(node);
                    if (!key || seen.has(key)) continue;
                    seen.add(key);
                    rows.push({ key, ...this.CreativeAssetSelectionData(node) });
                }
                return rows.sort((left, right) => String(left.name).localeCompare(String(right.name)));
            },
            SelectCreativeAssetByKey(key) {
                const wanted = String(key || '');
                if (!wanted) return false;
                for (const node of this.scene?.transformNodes || []) {
                    if (node?.metadata?.cinterforgeAssetObject !== true || !this.IsCreativeSelectableAsset(node)) continue;
                    if (this.CreativeAssetKey(node) !== wanted) continue;
                    this.creativeAssetSelectionPlacement = node;
                    this.RefreshCreativeAssetSelection();
                    return true;
                }
                return false;
            },
            CreativeAssetSelectionData(placement = this.creativeAssetSelectionPlacement) {
                if (!placement) {
                    return null;
                }
                placement.computeWorldMatrix?.(true);
                const scaling = new BABYLON.Vector3();
                const rotation = new BABYLON.Quaternion();
                const position = new BABYLON.Vector3();
                placement.getWorldMatrix().decompose(scaling, rotation, position);
                const euler = rotation.toEulerAngles();
                return {
                    name: String(placement.metadata?.cinterforgeAssetName || placement.name || 'Asset'),
                    path: String(placement.metadata?.cinterforgeAssetPath || ''),
                    position: { x: position.x, y: position.y, z: position.z },
                    rotationDegrees: {
                        x: BABYLON.Tools.ToDegrees(euler.x),
                        y: BABYLON.Tools.ToDegrees(euler.y),
                        z: BABYLON.Tools.ToDegrees(euler.z)
                    },
                    scale: { x: scaling.x, y: scaling.y, z: scaling.z }
                };
            },
            RefreshCreativeAssetSelection() {
                const data = this.CreativeAssetSelectionData();
                window.CIFPlayerRPG?.ShowCreativeAssetSelection?.(data);
                return data;
            },
            SelectCreativeAsset(clientX, clientY) {
                // Hover is the visible asset under the pointer. Selection must use the
                // same resolved placement rather than doing a second pick that may hit a
                // replacement collider/proxy after hover decoration changed the scene.
                if (this.creativeAssetHoverPlacement && this.IsCreativeSelectableAsset(this.creativeAssetHoverPlacement)) {
                    this.creativeAssetSelectionPlacement = this.creativeAssetHoverPlacement;
                    this.RefreshCreativeAssetSelection();
                    console.info('[ifplayer-rpg] Testing Grounds asset selected', this.CreativeAssetSelectionData());
                    return true;
                }
                const canvas = scene.getEngine?.()?.getRenderingCanvas?.();
                const camera = scene.activeCamera;
                const rect = canvas?.getBoundingClientRect?.();
                if (!canvas || !camera || !rect) {
                    this.ClearCreativeAssetSelection();
                    return false;
                }

                const x = Number(clientX) - rect.left;
                const y = Number(clientY) - rect.top;
                // Asset selection must use the asset layer, not the scene's generic
                // top-most mesh. Testing Grounds contains authored bounds/proxies,
                // collision geometry, Ground, and Story geometry in the same scene;
                // any of those can otherwise steal the pick before the visible asset.
                const assetPick = scene.pick(
                    x,
                    y,
                    mesh => {
                        if (mesh?.isPickable === false || mesh?.visibility === 0) return false;
                        const placement = this.AssetPlacementForMesh(mesh);
                        return !!placement && this.IsCreativeSelectableAsset(placement);
                    },
                    false,
                    camera
                );
                const placement = assetPick?.hit ? this.AssetPlacementForMesh(assetPick.pickedMesh) : null;

                if (!placement) {
                    this.ClearCreativeAssetSelection();
                    this.ClearCreativeAssetHover();
                    return false;
                }

                this.creativeAssetSelectionPlacement = placement;
                this.RefreshCreativeAssetSelection();
                return true;
            },
            ClearCreativeAssetSelection() {
                this.creativeAssetSelectionPlacement = null;
                window.CIFPlayerRPG?.ShowCreativeAssetSelection?.(null);
            },
            HasCreativeAssetSelection() {
                return !!this.creativeAssetSelectionPlacement;
            },
            MarkCreativeAssetTransformDirty(placement) {
                if (placement?.metadata?.cinterforgeWorldTerrain === true) {
                    if (!window.CIFMapTerrain?.playInstances?.some(instance => instance.root === placement)) {
                        throw new Error('[ifplayer-rpg] selected Terrain object is not registered with Terrain authority');
                    }
                    window.CITestRuntime?.CommitPresentedNodeToAuthoredRestore?.(placement);
                    CIFMapTerrain.StoreSettings();
                    window.CIFWorldStore?.markWorldDataDirty?.();
                    console.info('[ifplayer-rpg] Terrain transform changed in Test', {
                        id: String(placement.metadata.terrainId || ''),
                        uci: String(placement.metadata.cinterforgeAssetUCI || '')
                    });
                    return;
                }
                const document = placement?.metadata?.cinterforgeMasterDocument;
                const nodeIndex = Number(placement?.metadata?.cinterforgeMasterNodeIndex);
                const node = document?.nodes?.[nodeIndex];
                if (!node) {
                    throw new Error('[ifplayer-rpg] selected asset has no authored glTF node');
                }
                const position = placement.position;
                const scaling = placement.scaling;
                let rotation = placement.rotationQuaternion;
                if (!rotation) {
                    rotation = BABYLON.Quaternion.FromEulerVector(placement.rotation || BABYLON.Vector3.Zero());
                }
                delete node.matrix;
                node.translation = [position.x, position.y, position.z];
                node.rotation = [rotation.x, rotation.y, rotation.z, rotation.w];
                node.scale = [scaling.x, scaling.y, scaling.z];
                window.CINTERFORGE_RPG_DIRTY_GLTF_DOCUMENTS = window.CINTERFORGE_RPG_DIRTY_GLTF_DOCUMENTS || new Map();
                window.CINTERFORGE_RPG_DIRTY_GLTF_DOCUMENTS.set(
                    String(placement.metadata?.cinterforgeMasterPath || 'TestingGrounds/testing_grounds.gltf'),
                    document
                );
            },
            DriveCreativeAsset(deltaSeconds, heldCodes) {
                const placement = this.creativeAssetSelectionPlacement;
                if (!placement || !(heldCodes instanceof Set)) {
                    return false;
                }
                const moveSpeed = 4.0;
                const turnSpeed = BABYLON.Tools.ToRadians(90);
                let changed = false;
                const movement = new BABYLON.Vector3(
                    (heldCodes.has('KeyL') ? 1 : 0) - (heldCodes.has('Period') ? 1 : 0),
                    0,
                    (heldCodes.has('KeyP') ? 1 : 0) - (heldCodes.has('Semicolon') ? 1 : 0)
                );
                if (movement.lengthSquared() > 0) {
                    movement.normalize().scaleInPlace(moveSpeed * Math.max(0, Number(deltaSeconds) || 0));
                    const parent = placement.parent;
                    if (parent?.getWorldMatrix) {
                        const inverseParent = parent.getWorldMatrix().clone();
                        inverseParent.invert();
                        const localMovement = BABYLON.Vector3.TransformNormal(movement, inverseParent);
                        placement.position.addInPlace(localMovement);
                    } else {
                        placement.position.addInPlace(movement);
                    }
                    changed = true;
                }
                const turnDirection = (heldCodes.has('BracketRight') ? 1 : 0) - (heldCodes.has('BracketLeft') ? 1 : 0);
                if (turnDirection) {
                    if (!placement.rotationQuaternion) {
                        placement.rotationQuaternion = BABYLON.Quaternion.FromEulerVector(placement.rotation || BABYLON.Vector3.Zero());
                        placement.rotation?.set?.(0, 0, 0);
                    }
                    const worldTurn = BABYLON.Quaternion.RotationAxis(BABYLON.Axis.Y, turnDirection * turnSpeed * Math.max(0, Number(deltaSeconds) || 0));
                    placement.rotationQuaternion = worldTurn.multiply(placement.rotationQuaternion).normalize();
                    changed = true;
                }
                if (changed) {
                    placement.computeWorldMatrix?.(true);
                    this.MarkCreativeAssetTransformDirty(placement);
                    this.RefreshCreativeAssetSelection();
                }
                return changed;
            },
            ApplyCreativeAssetInspectorTransform(values) {
                const placement = this.creativeAssetSelectionPlacement;
                if (!placement || !values) {
                    return false;
                }
                const worldPosition = new BABYLON.Vector3(Number(values.position?.x), Number(values.position?.y), Number(values.position?.z));
                const worldScale = new BABYLON.Vector3(Number(values.scale?.x), Number(values.scale?.y), Number(values.scale?.z));
                const worldRotation = BABYLON.Quaternion.FromEulerAngles(
                    BABYLON.Tools.ToRadians(Number(values.rotationDegrees?.x)),
                    BABYLON.Tools.ToRadians(Number(values.rotationDegrees?.y)),
                    BABYLON.Tools.ToRadians(Number(values.rotationDegrees?.z))
                );
                if (![worldPosition.x, worldPosition.y, worldPosition.z, worldScale.x, worldScale.y, worldScale.z].every(Number.isFinite)) {
                    return false;
                }
                const parent = placement.parent;
                if (parent?.getWorldMatrix) {
                    const inverseParent = parent.getWorldMatrix().clone();
                    inverseParent.invert();
                    placement.position.copyFrom(BABYLON.Vector3.TransformCoordinates(worldPosition, inverseParent));
                } else {
                    placement.position.copyFrom(worldPosition);
                }
                if (parent?.getWorldMatrix) {
                    const parentScale = new BABYLON.Vector3();
                    const parentRotation = new BABYLON.Quaternion();
                    const parentPosition = new BABYLON.Vector3();
                    parent.getWorldMatrix().decompose(parentScale, parentRotation, parentPosition);
                    placement.scaling.set(
                        worldScale.x / (parentScale.x || 1),
                        worldScale.y / (parentScale.y || 1),
                        worldScale.z / (parentScale.z || 1)
                    );
                    placement.rotationQuaternion = parentRotation.conjugate().multiply(worldRotation).normalize();
                } else {
                    placement.scaling.copyFrom(worldScale);
                    placement.rotationQuaternion = worldRotation;
                }
                placement.computeWorldMatrix?.(true);
                this.MarkCreativeAssetTransformDirty(placement);
                this.RefreshCreativeAssetSelection();
                return true;
            },
            async SaveLocalEdits(){
                const version=++creativeAssetSaveVersion;
                await saveCreativeAssetDocuments(version);
                return true;
            },
            Dispose(){
                if (testViewPersistenceTimeout) {
                    window.clearTimeout(testViewPersistenceTimeout);
                    testViewPersistenceTimeout=0;
                }
                if (ownsStandaloneTestView) writeSavedTestView(context());
                window.clearInterval(testViewPersistenceWatcher);
                window.removeEventListener('cinterforge-rpg-flight-changed',flightChanged);
                try{window.CIPlayerInteraction?.current?.Dispose?.();
                } catch (_) {
                }
                try{window.CIPlayerInventory?.current?.Dispose?.();
                } catch (_) {
                }
                // CIPlayerTime is shared by Map and Test for the lifetime of the
                // live Babylon scene. Testing Grounds may consume that service, but
                // it does not own it. Disposing Test augmentation must therefore
                // leave the shared sky/sun/moon/world-time environment alive for Map.
                try{scene.onBeforeRenderObservable.remove(updateObserver);
                } catch (_) {
                }
                try{scene.onBeforeRenderObservable.remove(teleportObserver);
                    }catch(_){} try{if(physicsReadyObserver)scene.onAfterPhysicsObservable?.remove?.(physicsReadyObserver);
                    } catch (_) {
                    }
                for(const p of physics){try{p?.dispose?.();
                } catch (_) {
                    }
                }
                for(const collisionCarrier of assetCollisionCarriers){try{collisionCarrier?.dispose?.();
                } catch (_) {
                    }
                }
                try{root.dispose(false,true);
                } catch (_) {
                }
                if (scene.__cinterforgeWorldSpaceAdapter===worldSpaceAdapter) {
                    delete scene.__cinterforgeWorldSpaceAdapter;
                }
                if (CITestRegressionWorld.current===world) {
                    CITestRegressionWorld.current=null;
                }
            }
        };
        if (!window.CIPlayerInventory?.Install) {
            throw new Error('[ifplayer-rpg] CIPlayerInventory.js is not loaded');
        }
        if (!window.CIPlayerInteraction?.Install) {
            throw new Error('[ifplayer-rpg] CIPlayerInteraction.js is not loaded');
        }
        if (!window.CIPlayerTime?.Install) {
            throw new Error('[ifplayer-rpg] CIPlayerTime.js is not loaded');
        }
        window.CIPlayerInventory.Install({scene,world});
        window.CIPlayerInteraction.Install({scene,world});
        window.CIPlayerTime.Install({scene,world});
        const structuralBounds=(()=>{
            let min=new BABYLON.Vector3(Infinity,Infinity,Infinity),max=new BABYLON.Vector3(-Infinity,-Infinity,-Infinity),count=0;
            for(const mesh of structuralMeshes||[]){
                try{mesh.computeWorldMatrix?.(true);
                    const box=mesh.getBoundingInfo?.()?.boundingBox;
                    if (!box) {
                        continue;
                    }
                    min=BABYLON.Vector3.Minimize(min,box.minimumWorld);
                    max=BABYLON.Vector3.Maximize(max,box.maximumWorld);
                    count+=1;
                    } catch (_) {
                    }
            }
            return count?{count,min:{x:min.x,y:min.y,z:min.z},max:{x:max.x,y:max.y,z:max.z}}:{count:0,min:null,max:null};
        })();
        trace?.('info','Regression world install complete',{
            totalSceneMeshes:scene.meshes?.length||0,structuralBounds,physicsAggregates:physics.length,pickups:pickups.length,doors:doors.length,combatTargets:combatTargets.length,
            activeCamera:String(scene.activeCamera?.name||''),cameraPosition:scene.activeCamera?.position?{x:scene.activeCamera.position.x,y:scene.activeCamera.position.y,z:scene.activeCamera.position.z}:null,
            cameraTarget:scene.activeCamera?.getTarget?.()?{x:scene.activeCamera.getTarget().x,y:scene.activeCamera.getTarget().y,z:scene.activeCamera.getTarget().z}:null
        });
        this.current=world;
         window.CINTERFORGE_RPG_REGRESSION_WORLD=world;
         return world;
    }
}
window.CITestWorldSpaceAdapter=CITestWorldSpaceAdapter;
window.CITestRegressionWorld=CITestRegressionWorld;

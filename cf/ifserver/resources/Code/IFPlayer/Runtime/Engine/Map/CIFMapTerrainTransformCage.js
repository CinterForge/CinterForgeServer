/*
 * CINTERFORGE MODULE PURPOSE
 * Kevin's direct-manipulation 3D transform cage for Map reference geometry.
 *
 * DESIGNER SETTINGS live in data/ifplayer-map-style.json so the cage's visual
 * design can be changed without editing JavaScript. STYLE below is only a safe
 * built-in default used if the JSON cannot be loaded.
 */
class CIFMapTerrainTransformCage {
    static STYLE={
        lineColor:[0.20,0.72,1.00], lineAlpha:.90, lineThickness:.045,
        cornerColor:[.92,.97,1.00], cornerAlpha:.96, cornerSize:.18,
        moveColor:[.25,1.00,.66], moveAlpha:.95, moveSize:.22,
        rotateColor:[1.00,.70,.22], rotateAlpha:.98, rotateSize:.24,
        panelOpacity:.92
    };

    static root=null;
        static target=null;
        static handles=[];
        static enabled=false;
        static drag=null;
        static panel=null;
        static hover=null;

    static Configure(style={}){
        const current=this.STYLE||{};
        for(const [key,value] of Object.entries(style||{})){
            if (Array.isArray(current[key])&&Array.isArray(value)) {
                current[key]=value.map(Number);
            }
            else if(typeof current[key]==='number'&&Number.isFinite(Number(value)))current[key]=Number(value);
        }
    }

    static Attach(target){this.Dispose();
        this.target=target;
        if (!target||!window.BABYLON||!babylonScene) {
            return;
        }
        this.Build();
        this.SetEnabled(false);
        this.Sync();
        }
    static SetEnabled(on){this.enabled=!!on;
        if (this.root) {
            this.root.setEnabled(this.enabled);
        }
        /* The numeric coordinate editor is the primary Terrain transform UI and is independent of the optional direct-manipulation cage. renderMapContextControls owns its visibility by Build category. */this.SyncPanel();
        if (typeof setLiveIndicator==='function') {
            setLiveIndicator(this.enabled?'Transform cage ON \u00b7 T to hide':'Transform cage OFF \u00b7 T to show');
        }
        }
    static Toggle(){if(!this.target)return false;
    this.SetEnabled(!this.enabled);
    return this.enabled;
    }

    static color(a){return new BABYLON.Color3(a[0],a[1],a[2]);
    }

    static material(name,color,alpha){const m=new BABYLON.StandardMaterial(name,babylonScene);
        m.diffuseColor=this.color(color);
        m.emissiveColor=this.color(color);
        m.specularColor=BABYLON.Color3.Black();
        m.alpha=alpha;
        m.disableLighting=true;
        return m;
        }
    static Build(){
        const B=BABYLON,S=this.STYLE;
        this.root=new B.TransformNode('map-transform-cage',babylonScene);
        const lineMat=this.material('map-transform-cage:line',S.lineColor,S.lineAlpha),cornerMat=this.material('map-transform-cage:corner',S.cornerColor,S.cornerAlpha),moveMat=this.material('map-transform-cage:move',S.moveColor,S.moveAlpha),rotateMat=this.material('map-transform-cage:rotate',S.rotateColor,S.rotateAlpha);
        const mk=(name,kind,mat)=>{const m=B.MeshBuilder.CreateBox(name,{size:1},babylonScene);
            m.parent=this.root;
            m.material=mat;
            m.isPickable=true;
            m.metadata={mapTransformCage:true,cageKind:kind};
            this.handles.push(m);
            return m;
            };
        for(let i=0;i<12;i++)mk(`map-cage-edge-${i}`,'edge',lineMat);
        for(let i=0;i<8;i++)mk(`map-cage-corner-${i}`,'scale',cornerMat);
        mk('map-cage-move-x','move-x',moveMat);
            mk('map-cage-move-y','move-y',moveMat);
            mk('map-cage-move-z','move-z',moveMat);
            mk('map-cage-rotate-y','rotate-y',rotateMat);
        this.InstallPointer();
        this.BuildPanel();
    }

    static BoundsLocal(){const c=window.CIFMapTerrain&&CIFMapTerrain.config;
        if (!c) {
            return null;
        }
        return {min:new BABYLON.Vector3(c.minX-.5,c.minY-.5,c.minZ-.5),max:new BABYLON.Vector3(c.maxX+.5,c.maxY+.5,c.maxZ+.5)};
        }
    static Sync(){if(!this.root||!this.target)return;
        const b=this.BoundsLocal();
        if (!b) {
            return;
        }
        this.root.position.copyFrom(this.target.position);
        this.root.rotationQuaternion=this.target.rotationQuaternion?this.target.rotationQuaternion.clone():BABYLON.Quaternion.FromEulerAngles(this.target.rotation.x,this.target.rotation.y,this.target.rotation.z);
        this.root.scaling.copyFrom(this.target.scaling);
        const min=b.min,max=b.max,c=min.add(max).scale(.5),sx=max.x-min.x,sy=max.y-min.y,sz=max.z-min.z,t=this.STYLE.lineThickness;
        const edges=this.handles.filter(h=>h.metadata.cageKind==='edge');
            let n=0;
            const edge=(p,s)=>{const e=edges[n++];
            e.position.copyFrom(p);
            e.scaling.copyFrom(s);
            };
        for(const y of [min.y,max.y])for(const z of [min.z,max.z])edge(new BABYLON.Vector3(c.x,y,z),new BABYLON.Vector3(sx,t,t));
        for(const x of [min.x,max.x])for(const z of [min.z,max.z])edge(new BABYLON.Vector3(x,c.y,z),new BABYLON.Vector3(t,sy,t));
        for(const x of [min.x,max.x])for(const y of [min.y,max.y])edge(new BABYLON.Vector3(x,y,c.z),new BABYLON.Vector3(t,t,sz));
        const corners=this.handles.filter(h=>h.metadata.cageKind==='scale');
            n=0;
            for(const x of [min.x,max.x])for(const y of [min.y,max.y])for(const z of [min.z,max.z]){const q=corners[n++];
            q.position.set(x,y,z);
            q.scaling.setAll(this.STYLE.cornerSize);
            }
        const set=(kind,p,size)=>{const h=this.handles.find(x=>x.metadata.cageKind===kind);
            h.position.copyFrom(p);
            h.scaling.setAll(size);
            };
        set('move-x',new BABYLON.Vector3(max.x+sx*.08,c.y,c.z),this.STYLE.moveSize);
            set('move-y',new BABYLON.Vector3(c.x,max.y+sy*.08,c.z),this.STYLE.moveSize);
            set('move-z',new BABYLON.Vector3(c.x,c.y,max.z+sz*.08),this.STYLE.moveSize);
            set('rotate-y',new BABYLON.Vector3(max.x+sx*.08,max.y+sy*.08,max.z+sz*.08),this.STYLE.rotateSize);
            this.SyncPanel();
    }
    /** Scale the castle around its authored bottom-center rather than its transform origin.
     * The bottom-center world point is captured before scaling and restored afterward,
     * so interactive scaling grows outward in X/Z and upward in Y without walking the
     * castle off the floor alignment the author already established. */
    static SetUniformScaleAnchored(value){
        if (!this.target) {
            return;
        }
        const b=this.BoundsLocal();
        if(!b){this.target.scaling.setAll(value);
        return;
        }
        this.target.computeWorldMatrix(true);
            const anchorLocal=new BABYLON.Vector3((b.min.x+b.max.x)*.5,b.min.y,(b.min.z+b.max.z)*.5);
        const before=BABYLON.Vector3.TransformCoordinates(anchorLocal,this.target.getWorldMatrix());
        this.target.scaling.setAll(Math.max(.01,value));
        this.target.computeWorldMatrix(true);
        const after=BABYLON.Vector3.TransformCoordinates(anchorLocal,this.target.getWorldMatrix());
        this.target.position.addInPlace(before.subtract(after));
        this.target.computeWorldMatrix(true);
    }

    static InstallPointer(){
        const canvas=mapCanvas||babylonScene.getEngine().getRenderingCanvas();
        if (!canvas) {
            return;
        }
        // Use event coordinates converted into Babylon render coordinates. Safari can
        // deliver our capture listener before scene.pointerX/Y has been refreshed,
        // which made the visible cage effectively unpickable.
        const pickAt=e=>{const rect=canvas.getBoundingClientRect(),engine=babylonScene.getEngine(),x=(e.clientX-rect.left)*(engine.getRenderWidth()/Math.max(1,rect.width)),y=(e.clientY-rect.top)*(engine.getRenderHeight()/Math.max(1,rect.height));
            return babylonScene.pick(x,y,m=>!!(m&&m.metadata&&m.metadata.mapTransformCage));
            };
        const setHover=mesh=>{if(this.hover===mesh)return;
            if(this.hover){this.hover.renderOutline=false;
            this.hover=null;
            }if(mesh){this.hover=mesh;
            mesh.outlineColor=BABYLON.Color3.White();
            mesh.outlineWidth=.08;
            mesh.renderOutline=true;
            canvas.style.cursor=mesh.metadata.cageKind==='rotate-y'?'ew-resize':(mesh.metadata.cageKind==='scale'?'nwse-resize':'move');
            }else canvas.style.cursor='';
            };
        const down=e=>{if(!this.enabled)return;
            const pick=pickAt(e);
            if (!pick||!pick.hit) {
                return;
            }
            const kind=pick.pickedMesh.metadata.cageKind;
            if (kind==='edge') {
                return;
            }
            e.preventDefault();
            e.stopPropagation();
            setHover(pick.pickedMesh);
            const p=this.target.position,s=this.target.scaling;
            this.drag={kind,x:e.clientX,y:e.clientY,pos:p.clone(),scale:s.x,yaw:this.target.rotationQuaternion?this.target.rotationQuaternion.toEulerAngles().y:this.target.rotation.y};
            try{babylonCamera.detachControl(canvas);
            }catch(_){};
            try{canvas.setPointerCapture(e.pointerId);
            }catch(_){}};
        const move=e=>{if(!this.enabled)return;
            if(!this.drag){const pick=pickAt(e);
            setHover(pick&&pick.hit?pick.pickedMesh:null);
            return;
            }e.preventDefault();
            e.stopPropagation();
            const d=this.drag,dx=e.clientX-d.x,dy=e.clientY-d.y,scale=Math.max(.01,(babylonCamera&&babylonCamera.radius||20)/500);
            if (d.kind==='move-x') {
                this.target.position.x=d.pos.x+dx*scale;
            }
            else if(d.kind==='move-z')this.target.position.z=d.pos.z+dx*scale;
            else if(d.kind==='move-y')this.target.position.y=d.pos.y-dy*scale;
            else if(d.kind==='scale'){const v=Math.max(.05,d.scale*(1+(dx-dy)/300));
            this.SetUniformScaleAnchored(v);
            }else if(d.kind==='rotate-y'){const yaw=d.yaw+dx*.01;
            this.target.rotationQuaternion=BABYLON.Quaternion.FromEulerAngles(0,yaw,0);
            }this.Sync();
            this.MarkDirty();
            };
        const up=e=>{if(!this.drag)return;
            this.drag=null;
            try{canvas.releasePointerCapture(e.pointerId);
            }catch(_){}try{babylonCamera.attachControl(canvas,true);
            }catch(_){}this.MarkDirty();
            };
        const leave=()=>{if(!this.drag)setHover(null);
        };
        canvas.addEventListener('pointerdown',down,true);
            canvas.addEventListener('pointermove',move,true);
            canvas.addEventListener('pointerup',up,true);
            canvas.addEventListener('pointercancel',up,true);
            canvas.addEventListener('pointerleave',leave,true);
            this._listeners=[canvas,down,move,up,leave];
    }
    /** Photoshop-style transform fields. Drag any X/Y/Z/Y\u00b0/Scale label left/right
     * to scrub its value; hold Shift for 10x movement. The number field remains
     * directly editable for exact authoring. */
    static BuildPanel(){
        let p=document.getElementById('map-transform-coordinates');
        if(!p){
            p=document.createElement('div');
            p.id='map-transform-coordinates';
            p.style.cssText=`position:absolute;right:8px;top:72px;z-index:35;padding:6px 8px;background:rgba(20,24,30,${this.STYLE.panelOpacity});border:1px solid #607080;font:11px sans-serif;color:#eee;display:flex;gap:5px;align-items:center;`;
            p.innerHTML='<b>T</b><label data-scrub="x">X <input data-k="x" type="number" step="0.1"></label><label data-scrub="y">Y <input data-k="y" type="number" step="0.1"></label><label data-scrub="z">Z <input data-k="z" type="number" step="0.1"></label><label data-scrub="yaw">Y\u00b0 <input data-k="yaw" type="number" step="1"></label><label data-scrub="scale">Scale <input data-k="scale" type="number" min="0.01" step="0.01"></label>';
            for(const i of p.querySelectorAll('input')){i.style.cssText='width:58px;background:#111923;color:#fff;border:1px solid #607080;padding:2px';
                i.addEventListener('change',()=>this.ApplyPanel());
                }
            (document.getElementById('map-terrain-tabs')||document.getElementById('viewport')).appendChild(p);
            for(const label of p.querySelectorAll('[data-scrub]')){
                label.style.cursor='ew-resize';
                label.title='Drag left/right to scrub \u00b7 Shift = 10\u00d7';
                label.addEventListener('pointerdown',e=>{
                    if (e.target&&e.target.tagName==='INPUT') {
                        return;
                    }
                    e.preventDefault();
                        const k=label.dataset.scrub,input=p.querySelector(`[data-k="${k}"]`),startX=e.clientX,startValue=Number(input.value)||0;
                    const baseStep=k==='yaw'?.5:(k==='scale'?.005:.05);
                    const move=ev=>{const multiplier=ev.shiftKey?10:1;
                        input.value=String(startValue+(ev.clientX-startX)*baseStep*multiplier);
                        this.ApplyPanel();
                        };
                    const up=()=>{window.removeEventListener('pointermove',move,true);
                        window.removeEventListener('pointerup',up,true);
                        this.MarkDirty();
                        };
                    window.addEventListener('pointermove',move,true);
                    window.addEventListener('pointerup',up,true);
                });
            }
        }
        this.panel=p;
    }

    static SyncPanel(){if(!this.panel||!this.target)return;
        const e=this.target.rotationQuaternion?this.target.rotationQuaternion.toEulerAngles():this.target.rotation;
        const vals={x:this.target.position.x,y:this.target.position.y,z:this.target.position.z,yaw:e.y*180/Math.PI,scale:this.target.scaling.x};
        for(const i of this.panel.querySelectorAll('input'))if(document.activeElement!==i)i.value=Number(vals[i.dataset.k]).toFixed(i.dataset.k==='yaw'?1:2);
        }
    static ApplyPanel(){if(!this.target)return;
        const get=k=>Number(this.panel.querySelector(`[data-k="${k}"]`).value),newScale=Math.max(.01,get('scale'));
        /* Numeric fields are exact authored transforms. Do not use anchored interactive scaling here: anchoring changes position after the author has entered exact X/Y/Z coordinates. */this.target.scaling.setAll(newScale);
        this.target.position.set(get('x'),get('y'),get('z'));
        this.target.rotationQuaternion=BABYLON.Quaternion.FromEulerAngles(0,get('yaw')*Math.PI/180,0);
        this.Sync();
        this.MarkDirty();
        }
    static MarkDirty(){if(window.CIFMapTerrain&&CIFMapTerrain.StoreTransform)CIFMapTerrain.StoreTransform();
        if (typeof markSpatialDirty==='function') {
            markSpatialDirty();
        }
        }
    static Dispose(){if(this._listeners){const [c,d,m,u,l]=this._listeners;
        c.removeEventListener('pointerdown',d,true);
        c.removeEventListener('pointermove',m,true);
        c.removeEventListener('pointerup',u,true);
        c.removeEventListener('pointercancel',u,true);
        c.removeEventListener('pointerleave',l,true);
        c.style.cursor='';
        this._listeners=null;
        }if(this.hover){this.hover.renderOutline=false;
        this.hover=null;
        }if(this.root)try{this.root.dispose(false,true);
        }catch(_){}if(this.panel)try{this.panel.remove();
        }catch(_){}this.root=null;
        this.target=null;
        this.handles=[];
        this.panel=null;
        this.drag=null;
        this.enabled=false;
        }
}
window.CIFMapTerrainTransformCage=CIFMapTerrainTransformCage;

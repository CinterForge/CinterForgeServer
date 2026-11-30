/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer presentation controller: CIPlayerTime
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
// CIPlayerTime
// Minecraft-speed RPG clock: one full 24-hour day in 20 real minutes. This
// module consumes CIFPlayerInput action serials and owns only world presentation.
class CIPlayerTime {
    static current=null;
    static IsActive(){return !!this.current;
    }

    static Install({scene,babylon}={}){
        if (this.current?.scene===scene) {
            return this.current;
        }
        this.current?.Dispose?.();
        const BABYLON=babylon||window.CINTERFORGE_RPG_BABYLON||window.BABYLON;
        if (!scene||!BABYLON) {
            throw new Error('[ifplayer] world time requires scene/shared Babylon 9.26.1 runtime');
        }
        const s={scene,BABYLON,hour:8,consumed:{},last:performance.now(),dayLengthSeconds:1200,lastSkyHour:NaN};

        const sky=BABYLON.MeshBuilder.CreateSphere('cinterforge-rpg-sky',{diameter:3200,segments:16,sideOrientation:BABYLON.Mesh.BACKSIDE},scene);
        sky.isPickable=false;
         sky.infiniteDistance=true;
        const mat=new BABYLON.StandardMaterial('cinterforge-rpg-sky-material',scene);
        mat.disableLighting=true;
            mat.disableDepthWrite=true;
            mat.backFaceCulling=false;
            mat.specularColor=new BABYLON.Color3(0,0,0);
            sky.material=mat;
        const tex=new BABYLON.DynamicTexture('cinterforge-rpg-sky-texture',{width:512,height:256},scene,false);
        mat.emissiveTexture=tex;
         mat.diffuseTexture=tex;
        s.sky=sky;
        s.material=mat;
        s.texture=tex;

        let sun=(scene.lights||[]).find(l=>String(l.name||'').toLowerCase().includes('sun'))||null;
        s.ownsSun=!sun;
        if (!sun) {
            sun=new BABYLON.DirectionalLight('cinterforge-rpg-sun',new BABYLON.Vector3(-.4,-1,.25),scene);
        }
        s.sun=sun;

        const celestialMaterial=(name,color)=>{
            const m=new BABYLON.StandardMaterial(name,scene);
                m.disableLighting=true;
                m.specularColor=new BABYLON.Color3(0,0,0);
            m.diffuseColor=color.clone();
            m.emissiveColor=color.clone();
            return m;
        };
        const sunMesh=BABYLON.MeshBuilder.CreateSphere('cinterforge-rpg-sun-disc',{diameter:52,segments:12},scene);
        sunMesh.material=celestialMaterial('cinterforge-rpg-sun-disc-material',new BABYLON.Color3(1.0,.78,.22));
            sunMesh.isPickable=false;
        const moonMesh=BABYLON.MeshBuilder.CreateSphere('cinterforge-rpg-moon-disc',{diameter:42,segments:12},scene);
        moonMesh.material=celestialMaterial('cinterforge-rpg-moon-disc-material',new BABYLON.Color3(.72,.80,1.0));
            moonMesh.isPickable=false;
        s.sunMesh=sunMesh;
        s.moonMesh=moonMesh;

        const read=a=>Number(window.CINTERFORGE_RPG_INPUT_STATE?.actionSerials?.[a])||0;
        const consume=(a,fn)=>{const n=read(a);
        if (n<=(s.consumed[a]||0)) {
            return;
        }
        s.consumed[a]=n;
        fn?.();
        };
        /* Play publishes these actions through CIFPlayerInput. Build intentionally has
           no RPG input controller, so give the shared world-time environment the same
           physical [ / ] controls when it is installed on the Build canvas. */
        const renderingCanvas=scene.getEngine?.().getRenderingCanvas?.()||null;
        const isRpgCanvas=String(renderingCanvas?.id||'')==='ifplayer-rpg-canvas';
        const buildTimeKey=e=>{
            if (isRpgCanvas||e.defaultPrevented||e.metaKey||e.ctrlKey||e.altKey) {
                return;
            }
            const tag=String(e.target?.tagName||'').toLowerCase();
            if (tag==='input'||tag==='textarea'||tag==='select'||e.target?.isContentEditable) {
                return;
            }
            if(e.code==='BracketLeft'){e.preventDefault();
                s.hour=(s.hour+23)%24;
                s.lastSkyHour=NaN;
                this.ApplyLight(s);
                this.DrawSky(s);
                }
            else if(e.code==='BracketRight'){e.preventDefault();
                s.hour=(s.hour+1)%24;
                s.lastSkyHour=NaN;
                this.ApplyLight(s);
                this.DrawSky(s);
                }
        };
        if (!isRpgCanvas) {
            window.addEventListener('keydown',buildTimeKey,true);
        }
        this.DrawSky(s);
        this.ApplyLight(s);
        const observer=scene.onBeforeRenderObservable.add(()=>{
            const now=performance.now(),dt=Math.min(.25,Math.max(0,(now-s.last)/1000));
            s.last=now;
            s.hour=(s.hour+dt*(24/s.dayLengthSeconds)+24)%24;
            consume('time_back_hour',()=>{s.hour=(s.hour+23)%24;s.lastSkyHour=NaN;});
            consume('time_forward_hour',()=>{s.hour=(s.hour+1)%24;s.lastSkyHour=NaN;});
            this.ApplyLight(s);
            // Redraw often enough that sunrise/sunset visibly blend instead of
            // changing in discrete day/night buckets, without uploading a 512x256
            // dynamic texture every render frame.
            if(!Number.isFinite(s.lastSkyHour)||Math.abs(s.hour-s.lastSkyHour)>.008||Math.abs(s.hour-s.lastSkyHour)>23){
                s.lastSkyHour=s.hour;
                this.DrawSky(s);
            }
        });
        s.observer=observer;
        s.Dispose=()=>{
            try{scene.onBeforeRenderObservable.remove(observer);
            } catch (_) {
            }
            try{sky.dispose();
            }catch(_){}try{tex.dispose();
            } catch (_) {
            }
            try{sunMesh.dispose();
            }catch(_){}try{moonMesh.dispose();
            } catch (_) {
            }
            if(!isRpgCanvas)try{window.removeEventListener('keydown',buildTimeKey,true);
            } catch (_) {
            }
            if(s.ownsSun)try{sun.dispose();
            } catch (_) {
            }
            if (this.current===s) {
                this.current=null;
            }
        };
        this.current=s;
        window.CINTERFORGE_RPG_WORLD_TIME=s;
        return s;
    }

    static FormatClock(){const h=this.current?.hour??0;
        const hh=Math.floor(h)%24,mm=Math.floor((h-Math.floor(h))*60);
        return `${String(hh).padStart(2,'0')}:${String(mm).padStart(2,'0')}`;
        }
    static SmoothStep(a,b,x){const t=Math.max(0,Math.min(1,(x-a)/(b-a)));
    return t*t*(3-2*t);
    }

    static Mix(a,b,t){return a.map((v,i)=>v+(b[i]-v)*t);
    }

    static Css(rgb,a=1){return `rgba(${Math.round(rgb[0]*255)},${Math.round(rgb[1]*255)},${Math.round(rgb[2]*255)},${a})`;
        }
    static ApplyLight(s){
        const BABYLON=s.BABYLON;
        const angle=((s.hour-6)/24)*Math.PI*2;
        const elevation=Math.sin(angle);
        const daylight=this.SmoothStep(-.18,.20,elevation);
        const twilight=1-Math.min(1,Math.abs(elevation)/.30);
        const camera=s.scene.activeCamera;
        const center=camera?.globalPosition||camera?.position||BABYLON.Vector3.Zero();
        const radius=760;
        const sx=Math.cos(angle)*radius, sy=elevation*radius, sz=Math.sin(angle)*radius*.18;
        s.sunMesh.position.copyFromFloats(center.x+sx,center.y+sy,center.z+sz);
        s.moonMesh.position.copyFromFloats(center.x-sx,center.y-sy,center.z-sz);
        if(s.sun){
            const dir=center.subtract(s.sunMesh.position).normalize();
            s.sun.direction.copyFrom(dir);
            s.sun.intensity=.045+daylight*1.05;
        }
        const night=[.025,.035,.075], day=[.24,.29,.34], dusk=[.18,.10,.13];
        let ambient=this.Mix(night,day,daylight);
        if (twilight>.01) {
            ambient=ambient.map((v,i)=>v+dusk[i]*twilight*.18);
        }
        s.scene.ambientColor=new BABYLON.Color3(...ambient);
        // The texture itself carries the sky palette. Keep this tint neutral so
        // its continuously interpolated colors are not thresholded a second time.
        s.material.emissiveColor=new BABYLON.Color3(1,1,1);
    }

    static DrawSky(s){
        const ctx=s.texture.getContext(),w=s.texture.getSize().width,h=s.texture.getSize().height;
        const angle=((s.hour-6)/24)*Math.PI*2,elevation=Math.sin(angle);
        const daylight=this.SmoothStep(-.18,.20,elevation), twilight=1-Math.min(1,Math.abs(elevation)/.28);
        const nightTop=[.018,.035,.090],nightBottom=[.055,.085,.16];
        const dayTop=[.27,.60,.91],dayBottom=[.72,.86,.97];
        const duskTop=[.28,.20,.38],duskBottom=[.92,.43,.22];
        let top=this.Mix(nightTop,dayTop,daylight),bottom=this.Mix(nightBottom,dayBottom,daylight);
        const duskStrength=twilight*(1-Math.abs(daylight-.5)*1.2);
        top=this.Mix(top,duskTop,Math.max(0,duskStrength*.65));
        bottom=this.Mix(bottom,duskBottom,Math.max(0,duskStrength*.82));
        const g=ctx.createLinearGradient(0,0,0,h);
            g.addColorStop(0,this.Css(top));
            g.addColorStop(1,this.Css(bottom));
            ctx.fillStyle=g;
            ctx.fillRect(0,0,w,h);
        ctx.imageSmoothingEnabled=false;
        const starAlpha=Math.pow(1-daylight,1.7);
        if(starAlpha>.01){ctx.fillStyle=this.Css([1,1,.9],.88*starAlpha);
            for(let i=0;
            i<70;
            i++){const x=(i*79+17)%w,y=(i*47+13)%170;
            ctx.fillRect(x,y,2,2);
            }}
        const cloudAlpha=.10+.50*daylight;
        ctx.fillStyle=this.Css([1,1,1],cloudAlpha);
            for(let i=0;i<9;i++){const x=(i*73+31)%w,y=35+(i%4)*23;
            ctx.fillRect(x,y,44,8);
            ctx.fillRect(x+10,y-6,22,6);
            }
        s.texture.update(false);
    }
}
window.CIPlayerTime=CIPlayerTime;

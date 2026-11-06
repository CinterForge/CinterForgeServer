#!/usr/bin/env python3
"""Browser regression for the complete IFPlayer Assets workspace.

Runs the production CIFRuntime/CIFAssetBrowser classes in Chromium with a
stateful in-browser runtime fixture.  The fixture emulates provider/index I/O but
keeps the real DOM/navigation/save/delete/sync/staging code under test.
"""
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[3]
RUNTIME_JS = ROOT / "Runtime/Engine/Play/CIFRuntime.js"
ASSETS_JS = ROOT / "Runtime/Engine/Asset/CIFAssetBrowser.js"

HTML = r'''<!doctype html><html><body>
<div id="if_root"><section id="objaverse-browser"><header id="objaverse-head">
<div id="asset-head-row-primary"><strong id="objaverse-title"></strong><span id="objaverse-status"></span><nav id="asset-search-tabs">
<button data-asset-kind="objaverse" id="asset-tab-objaverse"></button><button data-asset-kind="pd12m" id="asset-tab-images"></button><button data-asset-kind="mixamo" id="asset-tab-animations"></button><button data-asset-kind="saved" id="asset-tab-saved"></button><button id="asset-sync-button"></button></nav></div>
<div class="asset-head-tab-row" id="asset-head-row-secondary"><nav id="mixamo-search-tabs" hidden><button data-mixamo-kind="animation"></button><button data-mixamo-kind="character"></button></nav><nav id="saved-assets-tabs" hidden><button data-saved-category="Images"></button><button data-saved-category="Objects"></button><button data-saved-category="Animated"></button></nav></div>
<div class="asset-head-tab-row" id="asset-head-row-tertiary"><nav id="mixamo-animation-categories" hidden></nav><nav id="saved-animated-tabs" hidden><button data-saved-animated="Mixamo"></button><button data-saved-animated="Fixed"></button></nav></div>
<div id="asset-head-row-search"><form id="objaverse-search-form"><input id="objaverse-search-input"><button id="objaverse-search-button"></button></form>
<label id="asset-character-picker-wrap" hidden><span id="asset-character-picker-label"></span><select id="asset-character-picker"></select></label>
<label id="asset-animation-category-picker-wrap" hidden><span id="asset-animation-category-picker-label"></span><select id="asset-animation-category-picker"></select></label>
<label id="asset-animation-picker-wrap" hidden><span id="asset-animation-picker-label"></span><select id="asset-animation-picker"></select></label></div>
</header><div id="objaverse-results" data-loaded="false"></div></section></div><div id="bottom-response"></div></body></html>'''

BOOTSTRAP = r'''
window.ifGetElementById=id=>document.getElementById(id);
window.ifQuerySelector=s=>document.querySelector(s);
window.ifQuerySelectorAll=s=>document.querySelectorAll(s);
window.uiString=(k,f)=>f;
window.ensureBabylon=async()=>{};
window.CINTERFORGE_IF_CONTROL_PORT=59999;
window.__calls=[]; window.__engines=[];
window.IntersectionObserver=class { constructor(cb,opts){this.cb=cb;this.opts=opts;this.targets=[];window.__lastObserver=this;} observe(x){this.targets.push(x);} unobserve(x){this.targets=this.targets.filter(t=>t!==x);} disconnect(){this.targets=[];} trigger(count=1){this.cb(this.targets.slice(0,count).map(target=>({target,isIntersecting:true})));} };
class E{constructor(c){this.c=c;this.disposed=false;window.__engines.push(this)}getRenderingCanvas(){return this.c}runRenderLoop(fn){this.fn=fn}stopRenderLoop(){}resize(){}dispose(){this.disposed=true}}
class S{constructor(e){this.e=e;this.meshes=[];this.animationGroups=[];this.nodes=[];this.imageProcessingConfiguration={exposure:1,contrast:1}}getNodes(){return this.nodes}render(){}dispose(){this.disposed=true}}
class C{constructor(){} attachControl(){} setTarget(){} };
class V{constructor(x=0,y=0,z=0){this.x=x;this.y=y;this.z=z}static Zero(){return new V()}static Minimize(a,b){return a}static Maximize(a,b){return a}static Distance(){return 1}add(){return this}scale(){return this}};
class AG{constructor(name,scene){this.name=name;this.targetedAnimations=[];this.from=0;this.to=20;if(scene)scene.animationGroups.push(this)}addTargetedAnimation(animation,target){this.targetedAnimations.push({animation,target})}stop(){}dispose(){}}
class Avatar{constructor(name,root){this.name=name;this.root=root}retargetAnimationGroup(group){return {name:'retargeted',targetedAnimations:group.targetedAnimations,from:0,to:20,onAnimationGroupEndObservable:{add(){}},start(){},pause(){},stop(){},goToFrame(){}}}}
window.BABYLON={Engine:E,Scene:S,Color4:class{},Color3:class{},ArcRotateCamera:C,HemisphericLight:class{},DirectionalLight:class{},PointLight:class{},Vector3:V,AnimationGroup:AG,AnimatorAvatar:Avatar,AnimationPropertiesOverride:class{},SceneLoader:{ImportMeshAsync:async(a,b,url,scene)=>{const u=String(url);const node={name:'Hips',id:'Hips',computeWorldMatrix(){}};scene.nodes.push(node);if(u.includes('preview-model-animation')||u.includes('saved-runtime-animation')){const g=new AG('Motion',scene);g.addTargetedAnimation({targetProperty:'rotationQuaternion'},node);return {meshes:[],skeletons:[]};}return {meshes:[],skeletons:[{returnToRest(){},bones:[{name:'Hips',id:'Hips',getTransformNode(){return node}}]}]};}}};
window.__saved={groups:{
 Images:[{folder:'Images/poster',name:'poster',category:'Images',last_viewed:'poster.jpg',versions:[{file:'poster.jpg',provider:'pd12m',metadata:{source:'PD12M',license:'CC0'}}]}],
 Objects:[{folder:'Objects/lantern',name:'lantern',category:'Objects',last_viewed:'lantern.glb',versions:[{file:'lantern.glb',provider:'objaverse',thumbnail_file:'lantern.thumb.jpg',metadata:{creator:'Maker',source:'Objaverse',license:'CC-BY-4.0',source_url:'https://example.invalid/source'}}]}],
 Animated:{Mixamo:[{folder:'Animated/Mixamo/hero',name:'hero',category:'Animated',subgroup:'Mixamo',last_viewed:'hero.glb',versions:[{file:'hero.glb',provider:'mixamo',metadata:{source:'Mixamo',license:'Mixamo'}}],default_animation:{folder:'Animations/walk',file:'walk.fbx',pose_frame:0}}],Fixed:[{folder:'Animated/Fixed/fixedhero',name:'fixedhero',category:'Animated',subgroup:'Fixed',last_viewed:'fixed.glb',versions:[{file:'fixed.glb',provider:'objaverse',metadata:{source:'Objaverse',license:'CC0'}}]}]},
 Animations:[{folder:'Animations/walk',name:'walk',category:'Animations',last_viewed:'walk.fbx',versions:[{file:'walk.fbx',provider:'mixamo',metadata:{source:'Mixamo',license:'Mixamo'}}]}]
}};
window.__chars=[{id:'abe',name:'Abe',file:'abe.glb',bone_count:65,license:'Mixamo',has_thumbnail:true},{id:'amy',name:'Amy',file:'amy.glb',bone_count:65,license:'Mixamo'},{id:'robot',name:'Robot',file:'robot.glb',bone_count:65,license:'Mixamo'}];
window.__anims=[{id:'walk',title:'Walking',file:'walk.fbx',frames:30},{id:'idle',title:'Idle Pose',file:'idle.fbx',frames:20},{id:'punch',title:'Punch Attack',file:'punch.fbx',frames:25},{id:'dance',title:'Dance Hip Hop',file:'dance.fbx',frames:40}];
window.__images=Array.from({length:120},(_,i)=>({id:'img'+i,title:'Image '+i,thumbnail_url:'/pd12m/thumb/'+i,source:'PD12M',license:'CC0',width:512,height:512}));
window.__objects=Array.from({length:120},(_,i)=>({uid:'obj'+i,name:'Object '+i,thumbnail_url:'/objaverse/thumb/obj'+i,creator:'Maker',license:'cc-by',is_downloadable:true}));
window.fetch=async(url,opts={})=>{
 const body=opts.body?JSON.parse(opts.body):{}; window.__calls.push({url:String(url),body});
 if(!String(url).endsWith('/assets/command')) return {ok:false,status:404,json:async()=>({ok:false,error:'unexpected URL'})};
 let payload={ok:true};
 if(body.operation==='search'){
   if(body.provider==='objaverse') payload={ok:true,results:window.__objects};
   else if(body.kind==='image') payload={ok:true,results:window.__images};
   else if(body.kind==='3d') payload={ok:true,results:window.__chars};
   else if(body.kind==='animation') payload={ok:true,results:window.__anims};
 }
 else if(body.operation==='stage') payload={ok:true,url:`_ifplayer_assets/${body.resource}-${body.kind||''}-${body.id||String(body.path||'file').replaceAll('/','_')}.bin`};
 else if(body.operation==='saved-list') payload={ok:true,...window.__saved};
 else if(body.operation==='download') payload={ok:true};
 else if(body.operation==='status'){
   if(body.provider==='objaverse') payload={ok:true,complete:true,model_ready:true,saved_path:'/saved/object.glb'};
   else if(body.kind==='animation') payload={ok:true,complete:true,relative_path:'Animations/walk/walk.fbx',saved_path:'/saved/walk.fbx'};
   else if(body.kind==='3d') payload={ok:true,complete:true,relative_path:'Animated/Mixamo/hero/hero.glb',saved_path:'/saved/hero.glb'};
   else payload={ok:true,complete:true,relative_path:'Images/image/image.jpg',saved_path:'/saved/image.jpg'};
 }
 else if(body.operation==='saved-delete'){
   for(const key of ['Images','Objects']) window.__saved.groups[key]=window.__saved.groups[key].filter(x=>x.folder!==body.folder);
   for(const key of ['Mixamo','Fixed']) window.__saved.groups.Animated[key]=window.__saved.groups.Animated[key].filter(x=>x.folder!==body.folder);
   payload={ok:true};
 }
 else if(body.operation==='saved-default-animation') payload={ok:true,manifest:{default_animation:{folder:body.animation_folder,file:body.animation_file,pose_frame:0}}};
 else if(body.operation==='saved-viewed'||body.operation==='saved-promote'||body.operation==='sync') payload={ok:true,message:'ok'};
 return {ok:true,status:200,json:async()=>payload};
};
'''


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path="/usr/bin/chromium", args=["--no-sandbox"])
        page = browser.new_page()
        page.set_content(HTML)
        page.add_script_tag(content=BOOTSTRAP)
        page.add_script_tag(path=str(RUNTIME_JS))
        page.add_script_tag(path=str(ASSETS_JS))
        page.evaluate("CIFAssetBrowser.Initialize()")

        # Objaverse: provider thumbnails for all returned search results are staged
        # eagerly and cached locally; this never renders/downloads the 3D models.
        page.evaluate("CIFAssetBrowser.SetMode('objaverse')")
        page.wait_for_timeout(100)
        assert page.locator('.objaverse-card').count() == 120
        assert page.evaluate("window.__calls.filter(x=>x.body.operation==='stage'&&x.body.resource==='objaverse-thumb').length") == 120
        assert page.evaluate("window.__calls.filter(x=>x.body.operation==='stage'&&x.body.resource==='objaverse-model').length") == 0
        srcs = page.locator('img.objaverse-thumb').evaluate_all("els=>els.slice(0,3).map(x=>x.getAttribute('src'))")
        assert all(src and not src.startswith('http') for src in srcs), srcs
        # Objaverse save/download and 3D preview both route through the command channel;
        # the model byte URL returned to Babylon remains relative.
        before_obj = page.evaluate("window.__calls.length")
        page.locator('.objaverse-card [data-action="download"]').first.click()
        page.wait_for_timeout(120)
        page.locator('.objaverse-card [data-action="preview"]').nth(1).click()
        page.wait_for_timeout(120)
        obj_calls = page.evaluate("window.__calls.slice(%d).map(x=>x.body)" % before_obj)
        assert any(x.get('operation')=='download' and x.get('provider')=='objaverse' for x in obj_calls), obj_calls
        assert any(x.get('operation')=='stage' and x.get('resource')=='objaverse-model' for x in obj_calls), obj_calls

        # PD12M: same visibility-driven behavior.
        page.evaluate("CIFAssetBrowser.SetMode('pd12m')")
        page.wait_for_timeout(50)
        base = page.evaluate("window.__calls.filter(x=>x.body.operation==='stage'&&x.body.resource==='image-thumb').length")
        page.evaluate("window.__lastObserver.trigger(4)")
        page.wait_for_timeout(50)
        assert page.evaluate("window.__calls.filter(x=>x.body.operation==='stage'&&x.body.resource==='image-thumb').length") - base == 4
        before_image = page.evaluate("window.__calls.length")
        page.locator('.asset-image-card [data-action="asset-download"]').first.click()
        page.wait_for_timeout(120)
        image_calls = page.evaluate("window.__calls.slice(%d).map(x=>x.body)" % before_image)
        assert any(x.get('operation')=='download' and x.get('kind')=='image' for x in image_calls), image_calls

        # Mixamo animations/categories and complete character catalog.
        page.evaluate("CIFAssetBrowser.SetMode('mixamo')")
        page.wait_for_timeout(50)
        assert page.locator('#mixamo-search-tabs').is_visible()
        labels = page.locator('#mixamo-animation-categories button').all_inner_texts()
        assert any('Locomotion' in x for x in labels) and any('Combat' in x for x in labels), labels
        before_anim = page.evaluate("window.__calls.length")
        page.locator('.asset-animation-card [data-action="asset-download"]').first.click()
        page.wait_for_timeout(120)
        # Character picker is populated from the same full Mixamo catalog.
        page.select_option('#asset-character-picker', 'abe')
        page.evaluate("CIFAssetBrowser.selectedCharacterId='abe'")
        page.evaluate("CIFAssetBrowser.LoadAnimationPreview(document.querySelector('.asset-animation-card'))")
        page.wait_for_timeout(120)
        anim_calls = page.evaluate("window.__calls.slice(%d).map(x=>x.body)" % before_anim)
        assert any(x.get('operation')=='download' and x.get('kind')=='animation' for x in anim_calls), anim_calls
        assert any(x.get('operation')=='stage' and x.get('resource')=='preview-model' and x.get('kind')=='3d' for x in anim_calls), anim_calls
        assert any(x.get('operation')=='stage' and x.get('resource')=='preview-model' and x.get('kind')=='animation' for x in anim_calls), anim_calls
        page.evaluate("CIFAssetBrowser.SetMixamoKind('character')")
        page.wait_for_timeout(50)
        assert page.locator('.asset-character-card').count() == 3
        assert page.locator('.asset-character-glyph').all_inner_texts() == ['T','T']
        assert page.locator('.asset-character-card img[data-staged-resource="character-thumb"]').count() == 1
        assert page.locator('#asset-animation-picker-wrap').is_visible()

        # Character save with selected default animation: animation first, then character, then manifest assignment.
        page.select_option('#asset-animation-picker', 'walk')
        before = page.evaluate("window.__calls.length")
        page.locator('.asset-character-card [data-action="character-save"]').first.click()
        page.wait_for_timeout(900)
        calls = page.evaluate("window.__calls.slice(%d).map(x=>x.body)" % before)
        downloads = [x for x in calls if x.get('operation') == 'download']
        assert downloads[:2] == [
            {'operation':'download','provider':'library','kind':'animation','id':'walk','q':'Walking'},
            {'operation':'download','provider':'library','kind':'3d','id':'abe','q':'Abe'},
        ], downloads
        defaults = [x for x in calls if x.get('operation') == 'saved-default-animation']
        assert defaults and defaults[-1]['animation_file'] == 'walk.fbx'

        # Saved second/third-level panels and relative staged media across every saved type.
        page.evaluate("CIFAssetBrowser.SetMode('saved')")
        page.wait_for_timeout(50)
        for category, animated in [('Images',None),('Objects',None),('Animated','Mixamo'),('Animated','Fixed')]:
            page.evaluate("([c,a])=>{CIFAssetBrowser.savedCategory=c;if(a)CIFAssetBrowser.savedAnimated=a;CIFAssetBrowser.ApplyModeText();CIFAssetBrowser.RenderSaved();}",[category,animated])
            assert page.locator('.saved-asset-card').count() == 1, (category, animated)
            if category == 'Animated': assert page.locator('#saved-animated-tabs').is_visible()
        # Attribution is visible in Saved Objects.
        page.evaluate("()=>{CIFAssetBrowser.savedCategory='Objects';CIFAssetBrowser.ApplyModeText();CIFAssetBrowser.RenderSaved();}")
        assert 'Maker' in page.locator('.saved-attribution').inner_text()
        before_saved_preview = page.evaluate("window.__calls.length")
        page.locator('.saved-asset-card [data-action="saved-preview"]').click()
        page.wait_for_timeout(120)
        saved_preview_calls = page.evaluate("window.__calls.slice(%d).map(x=>x.body)" % before_saved_preview)
        assert any(x.get('operation')=='stage' and x.get('resource')=='saved-file' for x in saved_preview_calls), saved_preview_calls
        # Mixamo Saved preview must also stage its assigned runtime animation.
        page.evaluate("()=>{CIFAssetBrowser.savedCategory='Animated';CIFAssetBrowser.savedAnimated='Mixamo';CIFAssetBrowser.ApplyModeText();CIFAssetBrowser.RenderSaved();}")
        before_mix_saved = page.evaluate("window.__calls.length")
        page.locator('.saved-asset-card [data-action="saved-preview"]').click()
        page.wait_for_timeout(120)
        mix_saved_calls = page.evaluate("window.__calls.slice(%d).map(x=>x.body)" % before_mix_saved)
        assert any(x.get('resource')=='saved-file' for x in mix_saved_calls), mix_saved_calls
        assert any(x.get('resource')=='saved-runtime-animation' for x in mix_saved_calls), mix_saved_calls
        # Fixed subgroup preview uses the same relative Saved-file staging path, without a default animation.
        page.evaluate("()=>{CIFAssetBrowser.savedCategory='Animated';CIFAssetBrowser.savedAnimated='Fixed';CIFAssetBrowser.ApplyModeText();CIFAssetBrowser.RenderSaved();}")
        before_fixed_saved = page.evaluate("window.__calls.length")
        page.locator('.saved-asset-card [data-action="saved-preview"]').click()
        page.wait_for_timeout(120)
        fixed_saved_calls = page.evaluate("window.__calls.slice(%d).map(x=>x.body)" % before_fixed_saved)
        assert any(x.get('resource')=='saved-file' for x in fixed_saved_calls), fixed_saved_calls
        assert not any(x.get('resource')=='saved-runtime-animation' for x in fixed_saved_calls), fixed_saved_calls
        # Return to Objects for delete.
        page.evaluate("()=>{CIFAssetBrowser.savedCategory='Objects';CIFAssetBrowser.ApplyModeText();CIFAssetBrowser.RenderSaved();}")

        # Delete through real click handler and refresh saved list.
        page.locator('.saved-asset-card [data-action="saved-delete"]').click()
        page.wait_for_timeout(100)
        assert page.evaluate("window.__saved.groups.Objects.length") == 0

        # Sync path.
        before_sync = page.evaluate("window.__calls.length")
        page.locator('#asset-sync-button').click()
        page.wait_for_timeout(100)
        assert any(x.get('operation') == 'sync' for x in page.evaluate("window.__calls.slice(%d).map(x=>x.body)" % before_sync))

        # No staged binary/image URL exposed to DOM is absolute/transient-port based.
        absolute = page.locator('img[src^="http://127.0.0.1"],img[src^="http://localhost"]').count()
        assert absolute == 0
        browser.close()
    print('ASSET_UI_FULL_REGRESSION_PASS')


if __name__ == '__main__':
    main()

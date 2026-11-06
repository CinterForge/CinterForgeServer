from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright


IFPLAYER = Path(__file__).resolve().parents[3]
RUNTIME_JS = IFPLAYER / "Runtime" / "Engine" / "Play" / "CIFRuntime.js"
ASSETS_JS = IFPLAYER / "Runtime" / "Engine" / "Asset" / "CIFAssetBrowser.js"
ASSETS_CSS = IFPLAYER / "Style" / "09-objaverse.css"


HTML = """<!doctype html><html><head></head><body>
<div id="if_root" class="if_objaverse-mode" style="position:fixed;inset:0;">
<section id="objaverse-browser"><header id="objaverse-head">
<div id="asset-head-row-primary"><strong id="objaverse-title"></strong><span id="objaverse-status"></span><nav id="asset-search-tabs">
<button data-asset-kind="objaverse" id="asset-tab-objaverse"></button><button data-asset-kind="pd12m" id="asset-tab-images"></button><button data-asset-kind="mixamo" id="asset-tab-animations"></button><button data-asset-kind="saved" id="asset-tab-saved"></button><button id="asset-sync-button"></button></nav></div>
<div class="asset-head-tab-row" id="asset-head-row-secondary"><nav id="mixamo-search-tabs" hidden><button data-mixamo-kind="animation"></button><button data-mixamo-kind="character"></button></nav><nav id="saved-assets-tabs" hidden><button data-saved-category="Images"></button><button data-saved-category="Objects"></button><button data-saved-category="Animated"></button></nav></div>
<div class="asset-head-tab-row" id="asset-head-row-tertiary"><nav id="mixamo-animation-categories" hidden></nav><nav id="saved-animated-tabs" hidden><button data-saved-animated="Mixamo"></button><button data-saved-animated="Fixed"></button></nav></div>
<div id="asset-head-row-search"><form id="objaverse-search-form"><input id="objaverse-search-input"><button id="objaverse-search-button"></button></form>
<label id="asset-character-picker-wrap" hidden><span id="asset-character-picker-label"></span><select id="asset-character-picker"></select></label>
<label id="asset-animation-category-picker-wrap" hidden><span id="asset-animation-category-picker-label"></span><select id="asset-animation-category-picker"></select></label>
<label id="asset-animation-picker-wrap" hidden><span id="asset-animation-picker-label"></span><select id="asset-animation-picker"></select></label></div>
</header><div id="objaverse-results" data-loaded="false"></div></section></div><div id="bottom-response"></div>
</body></html>"""


BOOTSTRAP = r"""
window.ifGetElementById=id=>document.getElementById(id);
window.ifQuerySelector=s=>document.querySelector(s);
window.ifQuerySelectorAll=s=>document.querySelectorAll(s);
window.uiString=(k,f)=>f;
window.ensureBabylon=async()=>{};
window.CINTERFORGE_IF_CONTROL_PORT=59999;
window.__stageCalls=[];
window.__rows=Array.from({length:120},(_,i)=>({id:'img'+i,title:'Image '+i,caption:'Image '+i,source:'PD12M',license:'CC0',thumbnail_url:'yes',width:512,height:512}));
"""


def _page():
    pw = sync_playwright().start()
    browser = pw.chromium.launch(headless=True, executable_path="/usr/bin/chromium", args=["--no-sandbox"])
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.set_content(HTML)
    page.add_style_tag(content=ASSETS_CSS.read_text(encoding="utf-8"))
    page.add_script_tag(content=BOOTSTRAP)
    page.add_script_tag(path=str(RUNTIME_JS))
    page.add_script_tag(path=str(ASSETS_JS))
    return pw, browser, page


def test_real_intersection_observer_bounds_pd12m_entry_staging():
    """Opening a real scrollable Assets panel must not stage the full result set."""
    pw, browser, page = _page()
    try:
        page.evaluate("""() => {
            CIFRuntime.assetCommand = async body => {
                if(body.operation === 'search' && body.kind === 'image') return {ok:true,results:window.__rows};
                if(body.operation === 'search' && body.kind === '3d') return {ok:true,results:[]};
                if(body.operation === 'search' && body.kind === 'animation') return {ok:true,results:[]};
                if(body.operation === 'saved-list') return {ok:true,groups:{Images:[],Objects:[],Animated:{Mixamo:[],Fixed:[]},Animations:[]}};
                if(body.operation === 'stage') { window.__stageCalls.push({...body}); return {ok:true,url:`_ifplayer_assets/${body.id}.jpg`}; }
                return {ok:true};
            };
            CIFRuntime.stagedAssetUrl = async (resource, params={}) => {
                const body={operation:'stage',resource,...params};
                const payload=await CIFRuntime.assetCommand(body);
                return payload.url;
            };
        }""")
        page.evaluate("CIFAssetBrowser.Initialize()")
        page.evaluate("CIFAssetBrowser.SetMode('pd12m')")
        page.wait_for_timeout(500)
        assert page.locator('.asset-image-card').count() == 120
        count = page.evaluate("window.__stageCalls.filter(x=>x.resource==='image-thumb').length")
        # 1280x800 shows only a small number of 245px x 190px cards. The 240px
        # observer margin may include roughly one extra row, but never all 120.
        assert 1 <= count <= 30, count
        assert page.evaluate("CIFAssetBrowser.stagedImageActive") <= 6

        # Scrolling should incrementally request more thumbnails, still not turn
        # the whole result corpus into an eager staging storm.
        page.locator('#objaverse-results').evaluate("el=>{el.scrollTop=el.scrollHeight;}")
        page.wait_for_timeout(400)
        after = page.evaluate("window.__stageCalls.filter(x=>x.resource==='image-thumb').length")
        assert after > count
        assert after < 120
    finally:
        browser.close()
        pw.stop()


def test_one_failed_thumbnail_does_not_break_panel_or_following_thumbnail():
    """A corrupt/provider-failed thumbnail must be isolated to its card."""
    pw, browser, page = _page()
    try:
        page.evaluate("""() => {
            let failed=false;
            CIFRuntime.assetCommand = async body => {
                if(body.operation === 'search' && body.kind === 'image') return {ok:true,results:window.__rows.slice(0,24)};
                if(body.operation === 'search' && (body.kind === '3d' || body.kind === 'animation')) return {ok:true,results:[]};
                if(body.operation === 'saved-list') return {ok:true,groups:{Images:[],Objects:[],Animated:{Mixamo:[],Fixed:[]},Animations:[]}};
                if(body.operation === 'stage') {
                    window.__stageCalls.push({...body});
                    if(!failed){failed=true; throw new Error('fixture truncated thumbnail');}
                    return {ok:true,url:`_ifplayer_assets/${body.id}.jpg`};
                }
                return {ok:true};
            };
            CIFRuntime.stagedAssetUrl = async (resource, params={}) => {
                const payload=await CIFRuntime.assetCommand({operation:'stage',resource,...params});
                return payload.url;
            };
        }""")
        page.evaluate("CIFAssetBrowser.Initialize()")
        page.evaluate("CIFAssetBrowser.SetMode('pd12m')")
        page.wait_for_timeout(500)
        calls = page.evaluate("window.__stageCalls.filter(x=>x.resource==='image-thumb').length")
        ready = page.locator('img[data-stage-ready="1"]').count()
        failed = page.locator('img[data-stage-failed="1"]').count()
        assert calls >= 2
        assert failed == 1
        assert ready >= 1
        assert page.locator('.asset-image-card').count() == 24
    finally:
        browser.close()
        pw.stop()

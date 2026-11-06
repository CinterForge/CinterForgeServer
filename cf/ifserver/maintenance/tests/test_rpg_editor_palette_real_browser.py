from pathlib import Path
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[3]

EXPECTED = ['character','animations','npc-dialog','skill','projectile','effect','vfx']


def _page():
    source = BeautifulSoup((ROOT / 'ifplayer.html').read_text(), 'html.parser')
    section = source.find(id='rpg-browser')
    assert section is not None
    css = (ROOT / 'Style/10-rpg.css').read_text()
    js = (ROOT / 'Runtime/Engine/Player/CIFPlayerRPG.js').read_text()

    pw = sync_playwright().start()
    browser = pw.chromium.launch(headless=True, executable_path='/usr/bin/chromium', args=['--no-sandbox'])
    page = browser.new_page(viewport={'width': 1200, 'height': 800})
    page.set_content(f'''<!doctype html><html><head><style>{css}</style></head><body>
      <div id="if_root" class="if_rpg-mode">{section}</div>
      <div id="bottom-explorer-status"></div>
    </body></html>''')
    page.add_script_tag(content='''
      window.ifGetElementById = id => document.getElementById(id);
      window.ifQuerySelectorAll = selector => document.querySelectorAll(selector);
      window.uiString = (key, fallback) => fallback;
      window.CIPlayerInventory = { SetMode(mode){ window.__inventoryMode = mode; } };
      window.CIFPlayerInput = { ClearRPGHeldInput(){}, ExitRPGPointerLock(){} };
    ''')
    page.add_script_tag(content=js)
    page.evaluate('window.CIFPlayerRPG.Initialize()')
    return pw, browser, page


def _visible_editors(page):
    return page.evaluate('''() => [...document.querySelectorAll('[data-rpg-editor]')]
      .filter(button => getComputedStyle(button).display !== 'none')
      .map(button => button.dataset.rpgEditor)''')


def test_seven_editor_buttons_start_visible_and_f7_palette_preserves_order():
    pw, browser, page = _page()
    try:
        assert page.locator('#rpg-tool-palette').is_visible()
        assert _visible_editors(page) == EXPECTED
        boxes=[page.locator(f'[data-rpg-editor="{tool}"]').bounding_box() for tool in EXPECTED]
        assert all(box is not None for box in boxes)
        assert max(abs(boxes[i]['y']-boxes[0]['y']) for i in range(1,len(boxes))) < 1.0
        palette=page.locator('#rpg-tool-palette').bounding_box()
        assert palette is not None
        assert boxes[-1]['x'] + boxes[-1]['width'] <= palette['x'] + palette['width'] + 1.0
        page.evaluate('window.CIFPlayerRPG.ToggleBuilderTools()')
        assert not page.locator('#rpg-tool-palette').is_visible()
        page.evaluate('window.CIFPlayerRPG.ToggleBuilderTools()')
        assert page.locator('#rpg-tool-palette').is_visible()
        assert page.locator('[data-rpg-mode-switch]').count() == 0
        assert page.locator('[data-rpg-editor]').count() == 7
    finally:
        browser.close(); pw.stop()


def test_editor_buttons_route_to_exact_retained_editor_and_f7_target_only_toggles_strip():
    pw, browser, page = _page()
    try:
        page.evaluate('''() => {
          window.__opened = [];
          window.CIFPlayerRPG.OpenEditorTool = async name => { window.__opened.push(name); return true; };
        }''')
        for tool in EXPECTED:
            page.locator(f'[data-rpg-editor="{tool}"]').click()
        assert page.evaluate('window.__opened') == EXPECTED

        page.evaluate('window.CIFPlayerRPG.ToggleBuilderTools()')
        assert not page.locator('#rpg-tool-palette').is_visible()
        page.evaluate('window.CIFPlayerRPG.ToggleBuilderTools()')
        assert page.locator('#rpg-tool-palette').is_visible()
        assert page.locator('#terrain-editor,#terrain-editor-panel,#mainMenu').count() == 0
    finally:
        browser.close(); pw.stop()


def test_every_editor_button_has_tooltip_and_icon():
    pw, browser, page = _page()
    try:
        for tool in EXPECTED:
            button=page.locator(f'[data-rpg-editor="{tool}"]')
            assert button.get_attribute('title')
            assert button.get_attribute('aria-label')
            assert button.locator('img').count() == 1
            assert button.locator('img').get_attribute('src').startswith('/rpg/ui/editor-buttons/')
    finally:
        browser.close(); pw.stop()

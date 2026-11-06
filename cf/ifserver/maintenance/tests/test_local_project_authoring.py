from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]



def test_assets_picker_is_explicit():
    s=(ROOT/'ifeditor.html').read_text()
    assert 'id="editor-choose-assets"' in s
    assert 'id="editor-assets-picker"' in s




def test_offline_editor_does_not_start_code_before_project_and_assets_mount():
    s=(ROOT/'Runtime/Engine/UI/CIFLobby.js').read_text()
    assert "if(!offlineEditorShell) await setStageMode('code', { persist: false });" in s
    assert 'openLocalAssetFiles()' in s





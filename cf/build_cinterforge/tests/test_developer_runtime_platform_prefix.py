from cf.build_cinterforge.orchestration import product_asset_sync as sync
def test_developer_runtime_prefix_uses_canonical_platform_name(monkeypatch):
 monkeypatch.delenv('CINTERFORGE_DEVELOPER_RUNTIME_CLOUDFLARE_PREFIX',raising=False)
 monkeypatch.setattr(sync.platform,'system',lambda:'Windows'); monkeypatch.setattr(sync.platform,'machine',lambda:'AMD64')
 assert sync._developer_runtime_prefix()=='developer-runtime/Windows-x86'


def test_developer_runtime_custom_prefix_stays_platform_scoped(monkeypatch):
 monkeypatch.setenv('CINTERFORGE_DEVELOPER_RUNTIME_CLOUDFLARE_PREFIX','custom/runtime/')
 monkeypatch.setattr(sync.platform,'system',lambda:'Darwin'); monkeypatch.setattr(sync.platform,'machine',lambda:'arm64')
 assert sync._developer_runtime_prefix()=='custom/runtime/Darwin-arm64'


def test_mac_publish_targets_include_windows_x86(monkeypatch,tmp_path):
 monkeypatch.setattr(sync.platform,'system',lambda:'Darwin'); monkeypatch.setattr(sync.platform,'machine',lambda:'arm64')
 prepared=[]; uploaded=[]
 from cf.build_cinterforge.runtime import developer_runtime_bundle as bundle
 def fake_prepare(repo,staging,target):
  prepared.append(target); staging.mkdir(parents=True,exist_ok=True); return {'roots':[1,2]}
 monkeypatch.setattr(bundle,'prepare_target_directory',fake_prepare)
 monkeypatch.setattr(sync,'_run_cloudflare_sync',lambda *a,**k: uploaded.append(k.get('prefix')) or True)
 sync.publish_developer_runtime(tmp_path,tmp_path/'config.json',no_publish=False)
 assert prepared==['Darwin-arm64','Windows-x86']
 assert uploaded==['developer-runtime/Darwin-arm64','developer-runtime/Windows-x86']

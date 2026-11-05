import os
from pathlib import Path
from cinter.build_cinterforge.interactiveFiction import build_if_story_pack_bundle as packs


def test_rmtree_strict_clears_permission_error_and_retries_delete(tmp_path, monkeypatch):
 root=tmp_path/'retired'; root.mkdir(); target=root/'pack.idx'; target.write_text('git pack index')
 real_rmtree=packs.shutil.rmtree
 calls={'count':0}

 def simulated_rmtree(path, onerror=None):
  calls['count']+=1
  if calls['count']==1:
   error=PermissionError(13,'Access is denied',str(target))
   onerror(os.unlink,str(target),(PermissionError,error,None))
   return real_rmtree(path,onerror=onerror)
  return real_rmtree(path,onerror=onerror)

 monkeypatch.setattr(packs.shutil,'rmtree',simulated_rmtree)
 packs._rmtree_strict(root,attempts=2,delay=0)
 assert not root.exists()

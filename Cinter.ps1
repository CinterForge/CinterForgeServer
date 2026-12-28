# Single public Server entrypoint for Windows PowerShell.
param([Parameter(ValueFromRemainingArguments=$true)][string[]]$CommandArgs)
$ErrorActionPreference = 'Stop'
$ServerRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:CINTER_SERVER_ROOT = $ServerRoot
$env:CINTER_REPO_ROOT = $ServerRoot
$env:PYTHONPATH = if ($env:PYTHONPATH) { "$ServerRoot;$env:PYTHONPATH" } else { $ServerRoot }
# The federation transport has the same independent owner lifecycle on Windows.
if ($CommandArgs.Count -ge 2 -and $CommandArgs[1] -eq 'federation') {
  Push-Location -LiteralPath $ServerRoot
  try { & python -B -m cf.hosted.federation_publish @CommandArgs } finally { Pop-Location }
  exit $LASTEXITCODE
}
if ($CommandArgs.Count -gt 0 -and ($CommandArgs[0] -in @('publish','steam-publish') -or
    ($CommandArgs[0] -eq 'all' -and ($CommandArgs[2] -eq 'publish' -or $CommandArgs[3] -eq 'publish')))) {
  Push-Location -LiteralPath $ServerRoot
  try { & python -B -m cf.hosted.federation_publish server @CommandArgs } finally { Pop-Location }
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
if ($CommandArgs.Count -eq 2 -and $CommandArgs[1] -eq 'serversdk' -and $CommandArgs[0] -in @('build','stage')) {
  & python -B (Join-Path $ServerRoot 'cf/build_cinterforge/runtime/server_sdk.py') $CommandArgs[0]
  exit $LASTEXITCODE
}
if ($CommandArgs.Count -ge 2 -and (
    $CommandArgs[1] -in @('runtime','environment-bases') -or
    ($CommandArgs[0] -in @('setup','build','stage','test','all','publish') -and $CommandArgs[1] -in @('mac','win','linux','all','runtimeenv')))) {
  & (Join-Path $ServerRoot 'cf/dispatch/Cinter.lifecycle.ps1') @CommandArgs
  exit $LASTEXITCODE
}
if ($CommandArgs.Count -ge 3 -and $CommandArgs[0] -in @('setup','build','stage','test','publish','inspect','all') -and
    $CommandArgs[1] -ne 'cinterforge-os' -and $CommandArgs[2] -in @('mac','linux','win')) {
  & python (Join-Path (Split-Path -Parent $ServerRoot) 'CinterForgeOS/build/creativeSuite/command.py') @CommandArgs
} else {
  & (Join-Path $ServerRoot 'cf/dispatch/Cinter.dispatch.ps1') @CommandArgs
}
exit $LASTEXITCODE

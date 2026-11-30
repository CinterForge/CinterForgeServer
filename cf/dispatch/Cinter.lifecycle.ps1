# DISPATCHER -- PowerShell command-routing implementation.
# Repo root is passed by the tiny launcher; never derive it from this file's
# location, since this dispatcher can be moved within its owning repository.
# Ownership: CinterForge lifecycle orchestration (migrated from Cinter).
# Preserve argument array, error propagation and existing command semantics.

[CmdletBinding(PositionalBinding=$true)]
param(
  [Parameter(ValueFromRemainingArguments=$true)]
  [string[]] $CommandArgs
)

# Cinter parent launcher (PowerShell).
#
# This script is the INTERNAL product wrapper. It is expected to live at the root
# of the parent Cinter repository and launch the CinterForge submodule. Product-only
# work such as registry generation/publishing, Cloudflare-backed registry
# downloads, USD/USDZ publishing, and other internal staging belongs here, not in
# the standalone CinterForge setup script.

$ErrorActionPreference = "Stop"

function Show-Usage {
  Write-Host "Usage: ./Cinter <setup|update|build|publish|steam-publish|run|fork|clone> [args...]"
  Write-Host ""
  Write-Host "Internal setup examples:"
  Write-Host "  ./Cinter setup"
  Write-Host "  ./Cinter setup registry"
  Write-Host "  ./Cinter setup --force-registry"
  Write-Host "  ./Cinter setup --nuclear"
  Write-Host "  ./Cinter setup --nuclear --dryrun"
  Write-Host "  ./Cinter setup --nuclear-registry --confirm-registry-delete"
  Write-Host "  ./Cinter setup --skip-model-sync"
  Write-Host "  ./Cinter setup no-publish"
  Write-Host ""
  Write-Host "Notes:"
  Write-Host "  - Registry/USD/Cloudflare product sync is owned by this Cinter wrapper."
  Write-Host "  - The nested CinterForge ./Cinter setup stays standalone and does not perform"
  Write-Host "    product registry/USD/Cloudflare staging."
}

$RepoRoot = (Resolve-Path $env:CINTER_REPO_ROOT).Path
# Standard Server platform lifecycle must precede legacy suite dispatch.
if ($CommandArgs.Count -ge 2 -and $CommandArgs[1] -in @('runtime','environment-bases')) {
  [Console]::Error.WriteLine('Retired Server target. Use ./Cinter.ps1 <setup|build|stage|test|all> <mac|win|linux|all> [publish <channel>].')
  exit 64
}
if ($CommandArgs.Count -ge 2 -and $CommandArgs[0] -in @('setup','build','stage','test','all','publish') -and
    $CommandArgs[1] -in @('mac','win','linux','all','runtimeenv')) {
  & python -B -c 'import sys; from cf.build_cinterforge.runtime.developer_runtime_bundle import server_lifecycle; sys.exit(server_lifecycle(sys.argv[1:]))' @CommandArgs
  exit $LASTEXITCODE
}
# CFOS is the sole owner of the Creative Suite application lifecycle.
# Delegate before the Server product setup and publishing paths are examined.
if ($CommandArgs.Count -ge 3 -and
    $CommandArgs[0] -in @('setup','build','stage','test','publish','inspect','all') -and
    $CommandArgs[1] -ne 'cinterforge-os' -and
    $CommandArgs[2] -in @('mac','linux','win')) {
  $SuiteCLI = Join-Path (Split-Path -Parent $RepoRoot) 'CinterForgeOS/build/creativeSuite/command.py'
  if (-not (Test-Path -LiteralPath $SuiteCLI -PathType Leaf)) { throw "Missing CFOS Creative Suite command: $SuiteCLI" }
  & python $SuiteCLI @CommandArgs
  exit $LASTEXITCODE
}

# Every command shows native terminal output and writes an operation-owned transcript.
# Powershell transcripts capture nested PowerShell/native output; they are not a
# replacement for application-owned build logs, but ensure the parent call is logged.
$ProgressOperation = if ($CommandArgs.Count -gt 0) { $CommandArgs[0] } else { 'help' }
$ProgressApp = if ($CommandArgs.Count -gt 1) { $CommandArgs[1] } else { $null }
$ProgressPlatform = if ($CommandArgs.Count -gt 2) { $CommandArgs[2] } else { $null }
$BuildsRoot = Join-Path $RepoRoot '../Builds'
if ($ProgressOperation -eq 'inspect' -or ($ProgressOperation -eq 'stage' -and $CommandArgs.Count -gt 3 -and $CommandArgs[3] -eq 'Inspect')) {
  $ProgressFolder = Join-Path $BuildsRoot 'CreativeSuite/Logs'
  $LogName = 'inspection'
  if ($ProgressOperation -eq 'inspect' -and $ProgressApp) { $LogName += "-$ProgressApp" }
  if ($ProgressOperation -eq 'stage') { $LogName += "-$ProgressApp-$ProgressPlatform" }
} elseif ($ProgressOperation -in @('build', 'stage', 'test', 'remove', 'publish', 'inspect') -and
    $ProgressApp -and $ProgressPlatform -in @('win', 'windows', 'mac', 'macos', 'linux')) {
  $ProductRoot = Join-Path $BuildsRoot "CreativeSuite/Built/$ProgressApp/$ProgressPlatform"
  $ProductVersion = '2026'
  $VersionMarker = Join-Path $ProductRoot 'CURRENT_VERSION'
  if (Test-Path -LiteralPath $VersionMarker) {
    $ProductVersion = (Get-Content -LiteralPath $VersionMarker -TotalCount 1).Trim()
  }
  if ($ProductVersion -notmatch '^[0-9]{4}(\.[0-9]{1,2}){0,2}(\.[0-9]+)*$') {
    throw "Invalid product version marker: $ProductVersion"
  }
  $ProgressFolder = Join-Path $ProductRoot "$ProductVersion/Logs"
  $LogName = "$ProgressOperation-$ProductVersion"
} elseif ($ProgressOperation -in @('build', 'stage', 'test', 'remove', 'publish', 'inspect') -and
          $ProgressApp -notin @('web', 'assets', 'builds') -and $ProgressOperation -ne 'publish') {
  $ProgressFolder = Join-Path $BuildsRoot 'CreativeSuite/Logs'
} elseif ($ProgressOperation -in @('setup', 'update')) {
  $ProgressFolder = Join-Path $BuildsRoot 'Logs/UpdateData'
} elseif ($ProgressOperation -eq 'steam-publish') {
  $ProgressFolder = Join-Path $BuildsRoot 'Logs/SteamPipe'
} else {
  $ProgressFolder = Join-Path $BuildsRoot 'Logs/Cinter'
}
if (-not $LogName) {
  # Stable name per command/scope; never append timestamps or process IDs.
  $LogName = $ProgressOperation
  foreach ($Part in @($ProgressApp, $ProgressPlatform)) {
    if ($Part -and $Part -cmatch '^[A-Za-z0-9][A-Za-z0-9_-]*$') {
      $LogName += "-$Part"
    }
  }
}
if ($ProgressOperation -eq 'setup') { $LogName = 'setup' }
New-Item -ItemType Directory -Force -Path $ProgressFolder | Out-Null
$ProgressLog = Join-Path $ProgressFolder "$LogName.log"
# Start-Transcript may append to an existing file; remove it to guarantee a
# current-run log, matching the Bash lifecycle dispatcher.
if (Test-Path -LiteralPath $ProgressLog) {
  Remove-Item -LiteralPath $ProgressLog -Force
}
Start-Transcript -LiteralPath $ProgressLog | Out-Null
Write-Host "[Cinter progress] log: $ProgressLog"
$CinterRoot = Split-Path -Parent $RepoRoot
$CinterLauncher = Join-Path $RepoRoot "cf/dispatch/Cinter.dispatch.ps1"

$ConfigPath = $env:CINTERFORGE_CONFIG_JSON
if (-not $ConfigPath -or $ConfigPath.Trim() -eq "") {
  $ConfigPath = Join-Path $HOME "dev\config.json"
}
if (-not (Test-Path -LiteralPath $ConfigPath)) {
  $Fallback = Join-Path $HOME "cfdev\config.json"
  if (Test-Path -LiteralPath $Fallback) { $ConfigPath = $Fallback }
}


function Assert-InternalConfig {
  if (Test-Path -LiteralPath $ConfigPath) { return }

  $msg = @"

ERROR: Missing internal CinterForge config file:
  $ConfigPath

This internal Cinter/CinterForge product setup requires ~/dev/config.json or ~/cfdev/config.json.
External/open-source CinterForge contributors should run setup from the CinterForge repo instead:
  cd CinterForge
  ./Cinter setup

Request the internal config from the CinterForge Repo Admin, then run this command again.
"@
  throw $msg
}

function Test-ArgPresent {
  param([string]$Needle, [string[]]$Values)
  foreach ($value in @($Values)) {
    if ($value -eq $Needle) { return $true }
  }
  return $false
}

function Get-CinterArgs {
  param([string[]]$Values)

  # Strip Cinter-only product setup flags before invoking the standalone CinterForge
  # launcher. CinterForge setup should not need to know about registry/USD/
  # Cloudflare product operations.
  $out = New-Object System.Collections.Generic.List[string]
  foreach ($value in @($Values)) {
    switch ($value) {
      "registry" { continue }
      "--registry" { continue }
      "--force-registry" { continue }
      "--nuclear" { continue }
      "--migrate" { continue }
      "--dryrun" { continue }
      "--nuclear-registry" { continue }
      "--confirm-registry-delete" { continue }
      "--skip-registry" { continue }
      "--skip-model-sync" { continue }
      "--skip-models" { continue }
      "no-publish" { continue }
      "--no-publish" { continue }
      default { [void]$out.Add($value) }
    }
  }
  return @($out.ToArray())
}

function Get-FileCountSafe {
  param([string]$Path)
  if (-not (Test-Path -LiteralPath $Path)) { return 0 }
  return @((Get-ChildItem -LiteralPath $Path -File -Recurse -ErrorAction SilentlyContinue)).Count
}

function Invoke-CinterUsdzSourcePublish {
  # Matches the Mac Cinter flow location/order. Windows cannot run the macOS USD
  # authoring tools (usdcat/usdzip), so source publishing is intentionally skipped
  # here and runtime USDZ assets are pulled from Cloudflare below.
  if ($env:HOPE_SETUP_SKIP_USDZ_PUBLISH -eq "1") {
    Write-Host "[Cinter setup][USDZ] Skipping USDZ source publish because HOPE_SETUP_SKIP_USDZ_PUBLISH=1"
    return
  }

  Write-Host "[Cinter setup][USDZ] USDZ source publish skipped: this machine is not macOS."
}

function Invoke-CinterProductDownloadSyncs {
  # Keep local runtime caches aligned with Cloudflare on every internal setup run.
  # These are product assets, so this belongs in the Cinter wrapper, not in the
  # standalone CinterForge setup used by external/open-source contributors.
  if ($env:HOPE_SETUP_SKIP_CLOUDFLARE_DOWNLOADS -eq "1") {
    Write-Host "[Cinter setup] Skipping Cloudflare download syncs because HOPE_SETUP_SKIP_CLOUDFLARE_DOWNLOADS=1"
    return
  }

  Assert-InternalConfig

  $CinterServer = Join-Path $CinterRoot "CinterForgeServer"
  $SyncScript = Join-Path $CinterServer "cf\build_cinterforge\publishing\cloudflare_r2_sync.py"
  $VenvPython = Join-Path $CinterServer "cinterenv\Scripts\python.exe"
  if (-not (Test-Path -LiteralPath $VenvPython)) {
    $VenvPython = Join-Path $CinterServer "cinterenv\bin\python"
  }

  if (-not (Test-Path -LiteralPath $SyncScript)) {
    Write-Host "[Cinter setup] Cloudflare sync script not found; skipping product download syncs: $SyncScript"
    return
  }

  if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Host "[Cinter setup] CinterForge venv python not found; skipping product download syncs: $VenvPython"
    return
  }

  $RegistryZipsDir = Join-Path $RepoRoot "..\Builds\Registry\Output\zips"
  $UsdzAssetsDir = Join-Path $RepoRoot "..\Builds\USD\USDZ\assets"
  New-Item -ItemType Directory -Force -Path $RegistryZipsDir | Out-Null
  New-Item -ItemType Directory -Force -Path $UsdzAssetsDir | Out-Null

  Write-Host "[Cinter setup] Syncing registry download cache from Cloudflare -> ../Builds/Registry/Output/zips"

  # Mac passes: --extension "". In PowerShell, passing an empty string to a native
  # process is unreliable, so use argparse's --option= form to pass the same empty
  # value intentionally.
  $registrySyncArgs = @(
    "download-sync",
    "--config", $ConfigPath,
    "--provider", "cloudflare_r2_registry",
    "--local", $RegistryZipsDir,
    "--extension="
  )

  & $VenvPython $SyncScript @registrySyncArgs
  if ($LASTEXITCODE -ne 0) {
    Write-Host "[Cinter setup] WARNING: Registry download sync failed."
  } else {
    $registryCount = Get-FileCountSafe -Path $RegistryZipsDir
    Write-Host "[Cinter setup] Registry download cache file count: $registryCount"
    if ($registryCount -eq 0) {
      Write-Host "[Cinter setup] WARNING: Registry download sync succeeded but no files were downloaded. Check cloudflare_r2_registry bucket/object_prefix in $ConfigPath."
    }
  }

  Write-Host "[Cinter setup] Syncing USDZ runtime assets from Cloudflare -> ../Builds/USD/USDZ/assets"
  $usdzSyncArgs = @(
    "download-sync",
    "--config", $ConfigPath,
    "--provider", "cloudflare_r2_usdz",
    "--local", $UsdzAssetsDir,
    "--extension", ".usdz"
  )

  & $VenvPython $SyncScript @usdzSyncArgs
  if ($LASTEXITCODE -ne 0) {
    Write-Host "[Cinter setup] WARNING: USDZ download sync failed."
  }
}

function Invoke-CinterSetupRegistryArtifacts {
  param(
    [bool]$RegistryRequested,
    [bool]$ForceRegistry
  )

  if (-not $RegistryRequested -and -not $ForceRegistry) {
    Write-Host "[Cinter setup] Registry generation not requested. Use './Cinter setup registry' to generate/upload registry artifacts."
    return
  }

  if ($env:HOPE_SETUP_SKIP_REGISTRY -eq "1") {
    Write-Host "[Cinter setup] Skipping registry artifact generation because HOPE_SETUP_SKIP_REGISTRY=1"
    return
  }

  Assert-InternalConfig

  $RegistryScript = Join-Path $RepoRoot "CinterServer\cinter\registry\create_registry.py"
  $VenvPython = Join-Path $RepoRoot "CinterServer\cinterenv\Scripts\python.exe"
  $CinterServer = Join-Path $CinterRoot "CinterForgeServer"

  if (-not (Test-Path -LiteralPath $RegistryScript)) {
    Write-Host "[Cinter setup] Registry script not found, skipping: $RegistryScript"
    return
  }

  if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Host "[Cinter setup] CinterServer venv python not found, skipping registry artifacts: $VenvPython"
    return
  }

  if (-not (Test-Path -LiteralPath $CinterServer)) {
    Write-Host "[Cinter setup] CinterForgeServer not found, skipping registry artifacts: $CinterServer"
    return
  }

  Write-Host "[Cinter setup] Generating/publishing compact registry artifacts..."
  Write-Host "[Cinter setup] Source data: ../Builds/Registry/UCReg"
  Write-Host "[Cinter setup] Output: ../Builds/Registry/Output"

  $registryArgs = @(
    "-m", "True",
    "-p", "False",
    "-y", "False",
    "-x", "True",
    "-d", "True",
    "-i", "False"
  )

  if ($ForceRegistry) {
    $registryArgs += "--force"
  }

  if ($env:HOPE_SETUP_NO_PUBLISH -eq "1") {
    $registryArgs += "--no-upload"
  }

  # create_registry.py owns registry staging and upload. Do not run a second
  # generic sync over Builds/Registry here, because that uploads internal working
  # folders such as WIZCST/ and Prices/. The only public registry upload payload
  # should be the prepared Upload contents produced by the registry script.
  $oldPythonPath = $env:PYTHONPATH
  $oldConfig = $env:CINTERFORGE_CONFIG_JSON
  try {
    $env:PYTHONPATH = "$RepoRoot\CinterServer;$CinterServer;$RepoRoot;$oldPythonPath"
    $env:CINTERFORGE_CONFIG_JSON = $ConfigPath
    & $VenvPython $RegistryScript @registryArgs
    if ($LASTEXITCODE -ne 0) { throw "[Cinter setup] Registry artifact generation failed with exit code $LASTEXITCODE" }
  }
  finally {
    $env:PYTHONPATH = $oldPythonPath
    $env:CINTERFORGE_CONFIG_JSON = $oldConfig
  }
}

if (-not $CommandArgs -or $CommandArgs.Count -lt 1) {
  Show-Usage
  exit 2
}

if (-not (Test-Path -LiteralPath $CinterRoot)) {
  throw "CinterForge folder not found: $CinterRoot. Run: git submodule update --init --recursive CinterForge"
}

if (-not (Test-Path -LiteralPath $CinterLauncher)) {
  throw "Cinter launcher not found: $CinterLauncher"
}

# Creative Suite app setup is separate from product setup.
if ($CommandArgs.Count -ge 3 -and $CommandArgs[0] -eq 'setup' -and
    $CommandArgs[2] -in @('mac', 'macos', 'linux', 'win', 'windows')) {
  $Tool = Join-Path $RepoRoot 'CinterForgeOS/build/creativeSuite/shared/build/setup_toolchain.py'
  & python $Tool @($CommandArgs | Select-Object -Skip 1)
  exit $LASTEXITCODE
}

# Source operations run before product configuration/setup dispatch.
if ($CommandArgs.Count -gt 0 -and $CommandArgs[0] -in @('fork', 'clone')) {
  $SourceTool = Join-Path (Split-Path -Parent $RepoRoot) 'CinterForgeOS/scripts/fork.py'
  if (-not (Test-Path -LiteralPath $SourceTool -PathType Leaf)) { throw "Missing CFOS fork/clone owner: $SourceTool" }
  & python $SourceTool @CommandArgs
  exit $LASTEXITCODE
}

$Command = ($CommandArgs[0] | ForEach-Object { $_.ToString() }).ToLowerInvariant()

if ($Command -eq "setup") {
  $NuclearRequested = Test-ArgPresent -Needle "--nuclear" -Values $CommandArgs
  $DryRunRequested = Test-ArgPresent -Needle "--dryrun" -Values $CommandArgs
  if ($DryRunRequested -and -not $NuclearRequested) { throw "[Cinter setup] --dryrun requires --nuclear." }
  $MigrateRequested = Test-ArgPresent -Needle "--migrate" -Values $CommandArgs
  if ($MigrateRequested -and -not $NuclearRequested) { throw "[Cinter setup] --migrate requires --nuclear." }
  if ($MigrateRequested -and $DryRunRequested) { throw "[Cinter setup] --migrate and --dryrun are separate modes." }
  if ($MigrateRequested) {
    $MigrationScript = Join-Path $CinterRoot "CinterForgeServer\cf\build_cinterforge\orchestration\nuclear_migrate.py"
    $Python = Join-Path $CinterRoot "Builds\cinterenv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { $Python = "python" }
    $SteamRoot = $env:CINTERFORGE_STEAM_APP_INSTALL_DIR
    if (-not $SteamRoot) {
      throw "[Cinter setup] Set CINTERFORGE_STEAM_APP_INSTALL_DIR to the OUTER Steam CinterForge directory before migrating."
    }
    $ReportRoot = Join-Path (Split-Path -Parent $RepoRoot) "Builds\Diagnostics"
    & $Python $MigrationScript --repo-root $RepoRoot --steam-root $SteamRoot --report-root $ReportRoot --execute
    exit $LASTEXITCODE
  }
  $NuclearRegistryRequested = Test-ArgPresent -Needle "--nuclear-registry" -Values $CommandArgs

  if ($NuclearRequested -and $NuclearRegistryRequested) {
    throw "[Cinter setup] --nuclear and --nuclear-registry are independent operations."
  }

  if ($NuclearRequested -or $NuclearRegistryRequested) {
    $NuclearScript = Join-Path $CinterRoot "CinterForgeServer\cf\build_cinterforge\orchestration\nuclear_runtime.py"
    $RuntimeRoot = Join-Path (Split-Path -Parent $RepoRoot) "Builds"

    if (-not (Test-Path -LiteralPath $NuclearScript -PathType Leaf)) {
      throw "[Cinter setup] Nuclear reset script not found: $NuclearScript"
    }

    # Use the project's Python first, then the system Python if needed.
    $Python = Join-Path $CinterRoot "Builds\cinterenv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
      $PythonCommand = Get-Command python -ErrorAction SilentlyContinue
      $Python = if ($PythonCommand) { $PythonCommand.Source } else { $null }
    }
    if (-not $Python) {
      throw "[Cinter setup] Python is required for --nuclear."
    }

    $NuclearArgs = @($NuclearScript, "--runtime-root", $RuntimeRoot)
    if ($NuclearRegistryRequested) {
      $NuclearArgs += "--registry-only"
      if (Test-ArgPresent -Needle "--confirm-registry-delete" -Values $CommandArgs) {
        $NuclearArgs += "--confirm-registry-delete"
      }
    }

    if ($DryRunRequested) { $NuclearArgs += "--dry-run" }
    & $Python @NuclearArgs
    if ($LASTEXITCODE -ne 0) {
      throw "[Cinter setup] Nuclear cleanup failed with exit code $LASTEXITCODE. Setup was not run."
    }
    if ($DryRunRequested) {
      $DiagnosticsScript = Join-Path $CinterRoot "CinterForgeServer\cf\build_cinterforge\orchestration\nuclear_diagnostics.py"
      & $Python $DiagnosticsScript --runtime-root $RuntimeRoot --dry-run
      exit $LASTEXITCODE
    }
    if ($NuclearRegistryRequested) {
      Write-Host "[Cinter setup] Registry-only cleanup complete. Registry regeneration is a separate maintainer operation."
      exit 0
    }
  }

  $NuclearSetupExitCode = 1
  try {
  $RegistryRequested = (Test-ArgPresent -Needle "registry" -Values $CommandArgs) -or (Test-ArgPresent -Needle "--registry" -Values $CommandArgs)
  $ForceRegistry = Test-ArgPresent -Needle "--force-registry" -Values $CommandArgs
  $NoPublish = (Test-ArgPresent -Needle "no-publish" -Values $CommandArgs) -or (Test-ArgPresent -Needle "--no-publish" -Values $CommandArgs)
  $CinterArgs = Get-CinterArgs -Values $CommandArgs

  # Keep Windows launcher behavior aligned with the Mac launcher: run CinterForge
  # setup first, then Cinter-owned product sync/generation steps.
  Push-Location $CinterRoot
  try {
    & $CinterLauncher @($CinterArgs)
    $cinterStatus = $LASTEXITCODE
  }
  finally {
    Pop-Location
  }

  if ($cinterStatus -ne 0) { exit $cinterStatus }

  $oldNoPublish = $env:HOPE_SETUP_NO_PUBLISH
  try {
    if ($NoPublish) { $env:HOPE_SETUP_NO_PUBLISH = "1" }
    Invoke-CinterUsdzSourcePublish
    Invoke-CinterProductDownloadSyncs
    Invoke-CinterSetupRegistryArtifacts -RegistryRequested $RegistryRequested -ForceRegistry $ForceRegistry
  }
  finally {
    $env:HOPE_SETUP_NO_PUBLISH = $oldNoPublish
  }

  $NuclearSetupExitCode = $LASTEXITCODE
  exit $NuclearSetupExitCode
  }
  finally {
    if ($NuclearRequested) {
      $DiagnosticsScript = Join-Path $CinterRoot "CinterForgeServer\cf\build_cinterforge\orchestration\nuclear_diagnostics.py"
      & $Python $DiagnosticsScript --runtime-root $RuntimeRoot --setup-exit-code $NuclearSetupExitCode
      if ($LASTEXITCODE -ne 0) {
        Write-Warning "Nuclear diagnostics failed; inspect the error above."
      }
    }
  }
}

# Application-specific operations are isolated in apps/<app>/win/.
# Bare publish follows the established product publishing path below.
if ($Command -eq 'publish' -and $CommandArgs.Count -gt 1) {
  $arguments = @($CommandArgs | Select-Object -Skip 1)
  if ($arguments.Count -lt 2 -or $arguments.Count -gt 3) {
    throw 'Usage: .\Cinter.ps1 publish <app> win [Debug|Release]'
  }
  $app = $arguments[0].ToLowerInvariant()
  $platform = $arguments[1].ToLowerInvariant()
  $configuration = if ($arguments.Count -eq 3) { $arguments[2] } else { 'Release' }
  if ($platform -eq 'windows') { $platform = 'win' }
  if ($platform -ne 'win' -or $app -eq 'all') { throw 'Publish requires one app and win platform.' }
  if ($configuration -ne 'Release') { throw 'Only staged Release applications may be published.' }
  $adapter = Join-Path $CinterRoot "CinterForgeOS/build/creativeSuite/apps/$app/win/publish.ps1"
  if (-not (Test-Path -LiteralPath $adapter -PathType Leaf)) { throw "Missing application publisher: $adapter" }
  & $adapter
  exit 0
}
if ($Command -eq 'remove') {
  $arguments = @($CommandArgs | Select-Object -Skip 1)
  if ($arguments.Count -lt 2 -or $arguments.Count -gt 3) {
    throw 'Usage: .\Cinter.ps1 remove <app> win [Debug|Release]'
  }
  $app = $arguments[0].ToLowerInvariant()
  $platform = $arguments[1].ToLowerInvariant()
  if ($platform -eq 'windows') { $platform = 'win' }
  if ($platform -ne 'win' -or $app -eq 'all') { throw 'Remove requires one app and win platform.' }
  $adapter = Join-Path $CinterRoot "CinterForgeOS/build/creativeSuite/apps/$app/win/remove.ps1"
  if (-not (Test-Path -LiteralPath $adapter -PathType Leaf)) { throw "Missing application remover: $adapter" }
  & $adapter
  exit 0
}

if ($Command -eq 'build' -or $Command -eq 'test' -or $Command -eq 'publish') {
  $argsAfter = @($CommandArgs | Select-Object -Skip 1)
  if ($Command -eq 'publish' -and $argsAfter.Count -eq 0) {
    # Preserve existing product publishing route below.
  } else {
    if ($argsAfter.Count -lt 2 -or $argsAfter.Count -gt 3) { throw "Usage: .\Cinter.ps1 $Command <app|all> <win|all> [headless]" }
    $app = $argsAfter[0].ToLowerInvariant()
    if ($app -eq 'codeoss') { $app = 'code-oss' }
    $platform = $argsAfter[1].ToLowerInvariant()
    if ($platform -eq 'windows') { $platform = 'win' }
    if ($platform -ne 'win' -and $platform -ne 'all') { throw "Native Windows Cinter only supports Windows target execution: $platform" }
    $mode = 'gui'
    if ($argsAfter.Count -eq 3) {
      if ($Command -ne 'test' -or $argsAfter[2] -ne 'headless') { throw 'Only test accepts the optional headless argument.' }
      $mode = 'headless'
    }
    $appsRoot = Join-Path $CinterRoot 'CinterForgeOS/build/creativeSuite/apps'
    $apps = if ($app -eq 'all') { @(Get-ChildItem -LiteralPath $appsRoot -Directory | ForEach-Object Name) } else { @($app) }
    $failures = 0
    foreach ($item in $apps) {
      $script = if ($Command -eq 'test') { Join-Path $appsRoot "$item/test/test.ps1" } else { Join-Path $appsRoot "$item/win/$Command.ps1" }
      if (-not (Test-Path -LiteralPath $script -PathType Leaf)) {
        Write-Error "No Windows $Command adapter: $script" -ErrorAction Continue
        $failures++
        continue
      }
      try {
        if ($Command -eq 'test') { & $script -Mode $mode }
        elseif ($Command -eq 'build') {
          & $script
          & (Join-Path $appsRoot "$item/win/stage.ps1")
        } else { & $script }
      } catch {
        Write-Error "Windows $Command failed for $item : $_" -ErrorAction Continue
        $failures++
      }
    }
    if ($failures -gt 0) { throw "$failures Windows $Command target(s) failed." }
    exit 0
  }
}

if ($Command -eq "steam-publish") {
  $Publisher = Join-Path $CinterRoot "CinterForgeServer\cf\build_cinterforge\publishing\steam\upload_to_steam.py"
  if (-not (Test-Path -LiteralPath $Publisher)) {
    throw "Public Steam publisher missing: $Publisher"
  }
  $PublishArgs = @($CommandArgs | Select-Object -Skip 1)
  $HasConfig = @($PublishArgs | Where-Object { $_ -eq "--steam-publish-config" -or $_ -like "--steam-publish-config=*" }).Count -gt 0
  if (-not $HasConfig -and -not $env:CINTERFORGE_STEAM_PUBLISH_CONFIG) {
    throw "Supply --steam-publish-config /path/to/config.json (or CINTERFORGE_STEAM_PUBLISH_CONFIG)."
  }
  if (-not $env:CINTERFORGE_STEAM_VDF_ROOT) {
    $env:CINTERFORGE_STEAM_VDF_ROOT = Join-Path (Split-Path $RepoRoot -Parent) "Builds\SteamPipe"
  }
  $Python = Join-Path (Split-Path $RepoRoot -Parent) "Builds\cinterenv\Scripts\python.exe"
  if (-not (Test-Path -LiteralPath $Python)) {
    throw "Cinter Python environment missing: $Python"
  }
  Push-Location $CinterRoot
  try {
    & $Python -u $Publisher @PublishArgs
    exit $LASTEXITCODE
  }
  finally {
    Pop-Location
  }
}

Push-Location $CinterRoot
try {
  & $CinterLauncher @($CommandArgs)
  exit $LASTEXITCODE
}
finally {
  Pop-Location
}

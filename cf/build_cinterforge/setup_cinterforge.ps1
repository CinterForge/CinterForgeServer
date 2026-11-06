[CmdletBinding(PositionalBinding=$true)]
param(
  [Parameter(ValueFromRemainingArguments=$true)]
  [string[]] $Args
)

# CinterForge developer bootstrap (Windows) - PowerShell 5.1 compatible.
#
# This script lives under:
#   CinterForgeServer\cf\build_cinterforge\setup_cinterforge.ps1
#
# It bootstraps the standalone CinterForge repo only. Product-only work such as
# registry publishing, USD/USDZ Cloudflare sync, and internal content staging is
# intentionally owned by the parent Cinter wrapper.
#
# The virtual environment is stored outside source at Builds\cinterenv.
# Positional arguments are not interpreted as alternate venv names.

# Global maintainer pipelines are retired; owners run product lifecycles.
foreach ($legacy in $Args) {
  if ($legacy -in @('--update-data','--update_data','--update-assets','--update_assets','--update-rags','--update_rags','--update-registry','--update_registry','--update-cinter','--update_cinter')) {
    throw "[setup] RETIRED: $legacy. Use Plugins/WebApp/Converter/CFOS owning lifecycle."
  }
}

$ScriptDir = (Resolve-Path $PSScriptRoot).Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..\..\..")).Path
$ServerDir = Join-Path $RepoRoot "CinterForgeServer"
# The Cinter checkout and Builds are siblings; RepoRoot is the CinterForge folder.
$BuildsRoot = Join-Path (Split-Path $RepoRoot -Parent) "Builds"
$VenvName = "cinterenv"
$VenvDir = Join-Path ($BuildsRoot) $VenvName
$LegacyVenvDir = Join-Path $ServerDir $VenvName
$PythonVersion = "3.10.0"

$SkipModels = $false
$RepairOnly = $false
$PreflightOnly = $false
$SkipHugo = $false
$IfOnly = $false
$NoPublish = $false
$GenerateBuildAssets = $false
$GenerateDlcs = $false
$UpdateData = $false
$UpdateRegistry = $false
$UpdateRags = $false
$UpdateCinter = $false
$UpdateAssets = $false
$AutoAssetRefresh = $false
$AssetDirtyCheck = $false
$ForceAssetRefresh = $false
$RepackAllAssets = $false
$AssetInputStateFile = Join-Path $BuildsRoot "Intermediates\Dirty\Assets\current_inputs.json"
$AssetAppliedStateFile = Join-Path $BuildsRoot "Intermediates\Dirty\Assets\applied_inputs.json"
$RagDirtySelectionFile = ""
$AssetDirtySelectionFile = ""
$UpdateImageSignatures = $false
$UpdateCardImages = $false
$BlockbenchOverride = $false
$ZMachineBackend = "javascript"
$ExpectZMachineBackend = $false
$BuildRpg = $false
$UploadPacks = $false
$SkipPackSync = $true
$TemplateAssetsAdded = 0
$TemplateAssetsUpdated = 0
$TemplateAssetsUnchanged = 0
$BuildsReportPath = Join-Path $BuildsRoot "BUILDS_REPORT.txt"
$BuildsReportWritten = $false

function Write-BuildsInventoryReport {
  $python = if (Get-Command python -ErrorAction SilentlyContinue) { "python" } elseif (Get-Command py -ErrorAction SilentlyContinue) { "py" } else { throw "Python is required to generate the Builds inventory." }
  & $python (Join-Path $PSScriptRoot "orchestration/builds_inventory.py") --repo-root $RepoRoot
  if ($LASTEXITCODE -ne 0) { throw "Builds inventory generation failed." }
  $script:BuildsReportWritten = $true
}

function Repair-BuildsPreflight {
  # Builds contains independent product/tool trees owned by different producers.
  # Setup must never infer that one existing tree is a legacy alias of another
  # and move/delete generated or maintainer content automatically.
  $Builds = $BuildsRoot
  New-Item -ItemType Directory -Force -Path $Builds | Out-Null
  Write-Host "[repair] Builds layout: automatic relocation disabled; preserving legacy and canonical producer-owned trees in place."
}

function Exit-SetupSuccess {
  if (-not $script:BuildsReportWritten) { Write-BuildsInventoryReport }
  exit 0
}

# Every setup/update mode starts with repair before environment acquisition or
# generated-data work. A repair failure writes the full Builds report first.
Repair-BuildsPreflight

# Setup is a consumer/download path. Never allow setup or tester machines to publish local artifacts.
$env:CINTERFORGE_SETUP_DISABLE_UPLOADS = "1"
Remove-Item Env:CINTERFORGE_CLOUDFLARE_UPLOADS_ALLOWED -ErrorAction SilentlyContinue

foreach ($arg in $Args) {
  if ($ExpectZMachineBackend) {
    if ($arg -notin @("bocfel", "javascript", "both")) {
      throw "[setup] ERROR: --zmachine-backend must be one of: bocfel, javascript, both (got: $arg)."
    }
    $ZMachineBackend = $arg
    $ExpectZMachineBackend = $false
    continue
  }
  switch ($arg) {
    "repair" { $RepairOnly = $true; continue }
    "--repair" { $RepairOnly = $true; continue }
    "--repair-only" { $RepairOnly = $true; continue }
    "preflight" { $PreflightOnly = $true; continue }
    "--preflight" { $PreflightOnly = $true; continue }
    "--skip-model-sync" { $SkipModels = $true; continue }
    "--skip-models" { $SkipModels = $true; continue }
    "--skip-hugo" { $SkipHugo = $true; continue }
    "--skip-site" { $SkipHugo = $true; continue }
    "--if-only" { $IfOnly = $true; $SkipModels = $true; $SkipHugo = $true; $SkipPackSync = $true; continue }
    "no-publish" { $NoPublish = $true; continue }
    "--no-publish" { $NoPublish = $true; continue }
    "--generate-assets" { $GenerateBuildAssets = $true; continue }
    "--update-assets" { $UpdateAssets = $true; $GenerateBuildAssets = $true; $AssetDirtyCheck = $true; continue }
    "--update_assets" { $UpdateAssets = $true; $GenerateBuildAssets = $true; $AssetDirtyCheck = $true; continue }
    "--generate-build-assets" { $GenerateBuildAssets = $true; continue }
    "--force-assets" { $GenerateBuildAssets = $true; $ForceAssetRefresh = $true; continue }
    "--repack-all-assets" { $RepackAllAssets = $true; $UpdateAssets = $true; $GenerateBuildAssets = $true; $AssetDirtyCheck = $true; continue }
    "--generate-dlcs" { $GenerateDlcs = $true; continue }
    "--generate-dlc" { $GenerateDlcs = $true; continue }
    "--update-dlcs" { $GenerateDlcs = $true; continue }
    "--update-dlc" { $GenerateDlcs = $true; continue }
    "--update_dlcs" { $GenerateDlcs = $true; continue }
    "--update_dlc" { $GenerateDlcs = $true; continue }
    "--update-data" { $UpdateData = $true; $UpdateRegistry = $true; $UpdateRags = $true; $GenerateBuildAssets = $true; $AssetDirtyCheck = $true; continue }
    "--update_data" { $UpdateData = $true; $UpdateRegistry = $true; $UpdateRags = $true; $GenerateBuildAssets = $true; $AssetDirtyCheck = $true; continue }
    "--update-registry" { $UpdateRegistry = $true; continue }
    "--update_registry" { $UpdateRegistry = $true; continue }
    "registry" { $UpdateRegistry = $true; continue }
    "--registry" { $UpdateRegistry = $true; continue }
    "--update-rags" { $UpdateRags = $true; continue }
    "--update_rags" { $UpdateRags = $true; continue }
    "--update-cinter" { $UpdateCinter = $true; $UpdateRags = $true; $GenerateBuildAssets = $true; continue }
    "--update_cinter" { $UpdateCinter = $true; $UpdateRags = $true; $GenerateBuildAssets = $true; continue }
    "--update-image-signatures" { $UpdateImageSignatures = $true; continue }
    "--update_image_signatures" { $UpdateImageSignatures = $true; continue }
    "--update-card-images" { $UpdateCardImages = $true; $UpdateImageSignatures = $true; continue }
    "--update_card_images" { $UpdateCardImages = $true; $UpdateImageSignatures = $true; continue }
    "--blockbench-override" { $BlockbenchOverride = $true; continue }
    "--skip-blockbench" { $BlockbenchOverride = $true; continue }
    "--zmachine-backend" { $ExpectZMachineBackend = $true; continue }
    "--build-rpg" { $BuildRpg = $true; continue }
    "--update-rpg" { $BuildRpg = $true; continue }
    "--upload-packs" { Write-Host "[setup] WARNING: --upload-packs ignored; setup is download-only and cannot upload Pack/MOD cards."; $UploadPacks = $false; continue }
    "--publish-packs" { Write-Host "[setup] WARNING: --publish-packs ignored; setup is download-only and cannot upload Pack/MOD cards."; $UploadPacks = $false; continue }
    "--sync-packs" { $SkipPackSync = $false; continue }
    "--download-packs" { $SkipPackSync = $false; continue }
    "--skip-pack-sync" { $SkipPackSync = $true; continue }
    "--skip-packs-download" { $SkipPackSync = $true; continue }
    "registry" { continue }
    "--registry" { continue }
    "--force-registry" { continue }
    "--skip-registry" { continue }
    "setup" { continue }
    default {
      throw "[setup] ERROR: unsupported setup argument: $arg. Refusing to continue because an unknown flag could accidentally run plain setup."
    }
  }
}
if ($ExpectZMachineBackend) {
  throw "[setup] ERROR: --zmachine-backend requires one of: bocfel, javascript, both."
}

if ($PreflightOnly) {
  Write-BuildsInventoryReport
  $python = if (Get-Command python -ErrorAction SilentlyContinue) { "python" } elseif (Get-Command py -ErrorAction SilentlyContinue) { "py" } else { throw "Python is required for --preflight." }
  & $python (Join-Path $PSScriptRoot "orchestration/preflight_handoff.py") --repo-root $RepoRoot --report-already-generated
  if ($LASTEXITCODE -ne 0) { throw "Preflight handoff staging failed." }
  Write-Host "[setup] Preflight complete. Upload $BuildsRoot\CinterForgePreflight.zip for sandbox testing."
  exit 0
}

if ($RepairOnly) {
  Write-Host "[repair] Repair-only mode complete."
  Exit-SetupSuccess
}


if ($env:CINTERFORGE_GENERATE_BUILD_ASSETS -match '^(1|true|TRUE|yes|YES|on|ON)$') {
  $GenerateBuildAssets = $true
}
if ($env:CINTERFORGE_GENERATE_DLCS -match '^(1|true|TRUE|yes|YES|on|ON)$') {
  $GenerateDlcs = $true
}

# Maintenance stages are intentionally separate:
#   --update-registry refreshes Registry data and stops.
#   --update-dlcs refreshes DLC/model data and stops.
#   --update-assets first retrieves published generated RAGs, then consumes current Registry/DLC/RAG/template inputs and rebuilds
#     only dirty generated templates/Packs.
#   --update-data composes Registry + Assistant model preparation + assets.
#   Legacy DLC generation runs only when explicitly requested.
if ($UpdateData) {
  $AutoAssetRefresh = $true
  Write-Host "[setup] Full data maintenance: Registry + five card-owned model assets + dirty asset rebuild."
} elseif ($UpdateRegistry -and -not $GenerateBuildAssets) {
  Write-Host "[setup] Registry-only mode will update Registry data and stop."
} elseif ($GenerateDlcs -and -not $GenerateBuildAssets) {
  Write-Host "[setup] DLC-only mode will update DLC/model data and stop."
} elseif ($GenerateBuildAssets) {
  Write-Host "[setup] Asset-only mode will rebuild only templates/Packs with changed watched inputs."
}

function Refresh-Path {
  $user = [Environment]::GetEnvironmentVariable("Path","User")
  $machine = [Environment]::GetEnvironmentVariable("Path","Machine")
  $combined = ""
  if ($user) { $combined = $user }
  if ($machine) {
    if ($combined) { $combined = $combined + ";" + $machine } else { $combined = $machine }
  }
  $env:Path = $combined
}

Write-Host "[setup] Repo root: $RepoRoot"
Write-Host "[setup] Server dir: $ServerDir"
Write-Host "[setup] Venv name: $VenvName"
Write-Host "[setup] Required Python version: $PythonVersion"


function Ensure-OpenRPGToolsSubtree {
  $SubtreePrefix = "ThirdParty/OpenRPGTools/3D-Action-RPG-JavaScript"
  $SubtreeDir = Join-Path $RepoRoot $SubtreePrefix
  $UpstreamUrl = if ($env:CINTERFORGE_OPENRPGTOOLS_URL) { $env:CINTERFORGE_OPENRPGTOOLS_URL } else { "https://github.com/hdevx/3D-Action-RPG-JavaScript.git" }
  $UpstreamBranch = if ($env:CINTERFORGE_OPENRPGTOOLS_BRANCH) { $env:CINTERFORGE_OPENRPGTOOLS_BRANCH } else { "main" }
  $RemoteName = "openrpgtools"

  # A complete vendored subtree is already usable and requires no Git metadata.
  # Git is required only when setup must fetch/materialize a missing subtree.
  if ((Test-Path -LiteralPath (Join-Path $SubtreeDir "index.html") -PathType Leaf) -and
      (Test-Path -LiteralPath (Join-Path $SubtreeDir "src") -PathType Container)) {
    Write-Host "[setup] OpenRPGTools subtree ready: $SubtreePrefix"
    return
  }
  if (Test-Path -LiteralPath $SubtreeDir) { throw "[setup] OpenRPGTools target exists but is incomplete: $SubtreeDir" }

  if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw "[setup] Git is required to prepare OpenRPGTools." }
  & git -C $RepoRoot rev-parse --show-toplevel *> $null
  if ($LASTEXITCODE -ne 0) { throw "[setup] OpenRPGTools subtree setup requires a Git checkout when the subtree is absent: $RepoRoot" }

  # Match the macOS setup behavior without using an expected native-command
  # failure as control flow. PowerShell can surface `git remote get-url` stderr
  # as a terminating NativeCommandError when the remote does not exist, even
  # when stderr is redirected. Query the remote names first and call get-url
  # only when this remote is actually present.
  $RemoteNames = @(& git -C $RepoRoot remote)
  if ($LASTEXITCODE -ne 0) { throw "[setup] Failed to list Git remotes for OpenRPGTools." }
  $RemoteExists = $false
  foreach ($Name in $RemoteNames) {
    if ([string]::Equals(([string]$Name).Trim(), $RemoteName, [System.StringComparison]::Ordinal)) {
      $RemoteExists = $true
      break
    }
  }

  $ExistingUrl = $null
  if ($RemoteExists) {
    $ExistingUrl = (& git -C $RepoRoot remote get-url $RemoteName)
    if ($LASTEXITCODE -ne 0) { throw "[setup] Failed to read OpenRPGTools upstream remote." }
  }

  if (-not $RemoteExists -or -not $ExistingUrl) {
    & git -C $RepoRoot remote add $RemoteName $UpstreamUrl
    if ($LASTEXITCODE -ne 0) { throw "[setup] Failed to add OpenRPGTools upstream remote." }
    Write-Host "[setup] OpenRPGTools upstream remote added: $RemoteName -> $UpstreamUrl"
  } elseif ($ExistingUrl.Trim() -ne $UpstreamUrl) {
    & git -C $RepoRoot remote set-url $RemoteName $UpstreamUrl
    if ($LASTEXITCODE -ne 0) { throw "[setup] Failed to update OpenRPGTools upstream remote." }
    Write-Host "[setup] OpenRPGTools upstream remote updated: $RemoteName -> $UpstreamUrl"
  }

  # Setup must work from a patched/dirty developer checkout. A real `git subtree
  # add` creates a commit and therefore refuses dirty tracked files. Materialize
  # the upstream tree as ordinary files here; after those files are committed,
  # subtree pull/split can manage the prefix without a submodule or nested .git.
  Write-Host "[setup] Materializing OpenRPGTools source tree (subtree files, no submodule)."
  & git -C $RepoRoot fetch $RemoteName $UpstreamBranch
  if ($LASTEXITCODE -ne 0) { throw "[setup] Failed to fetch OpenRPGTools $UpstreamBranch." }
  $ArchiveDir = Join-Path $BuildsRoot "InteractiveFiction/MaintainerTools/OpenRPGTools"
  $ArchivePath = Join-Path $ArchiveDir "openrpgtools.tar"
  New-Item -ItemType Directory -Force -Path $ArchiveDir | Out-Null
  New-Item -ItemType Directory -Force -Path $SubtreeDir | Out-Null
  & git -C $RepoRoot archive --format=tar "--output=$ArchivePath" FETCH_HEAD
  if ($LASTEXITCODE -ne 0) { throw "[setup] Failed to archive OpenRPGTools source." }
  & tar.exe -xf $ArchivePath -C $SubtreeDir
  if ($LASTEXITCODE -ne 0) { throw "[setup] Failed to extract OpenRPGTools source." }
  Remove-Item -Force -LiteralPath $ArchivePath -ErrorAction SilentlyContinue
  if (-not (Test-Path -LiteralPath (Join-Path $SubtreeDir "index.html") -PathType Leaf)) { throw "[setup] OpenRPGTools source materialization is incomplete." }
  Write-Host "[setup] OpenRPGTools source ready: $SubtreePrefix"
}

if ($BuildRpg) {
  Write-Host "[setup] RPG maintenance explicitly enabled (--build-rpg)."
  Ensure-OpenRPGToolsSubtree
} else {
  Write-Host "[setup] RPG maintenance skipped (default); preserving existing RPG source/assets. Use --build-rpg to enable it."
}

function Ensure-FBX2glTFRuntime {
  $ToolDir = Join-Path $BuildsRoot "InteractiveFiction/MaintainerTools/FBX2glTF"
  $Tool = Join-Path $ToolDir "FBX2glTF.exe"
  $Version = "v0.9.7"
  if ((Test-Path -LiteralPath $Tool -PathType Leaf)) {
    & $Tool --version *> $null
    if ($LASTEXITCODE -eq 0) { Write-Host "[setup] FBX2glTF runtime ready: $Tool"; return }
  }
  New-Item -ItemType Directory -Force -Path $ToolDir | Out-Null
  $Url = "https://github.com/facebookincubator/FBX2glTF/releases/download/$Version/FBX2glTF-windows-x64.exe"
  $Part = "$Tool.part"
  Write-Host "[setup] Installing FBX2glTF $Version for Mixamo preview/RPG animation assets."
  Invoke-WebRequest -Uri $Url -OutFile $Part -UseBasicParsing
  Move-Item -Force -LiteralPath $Part -Destination $Tool
  & $Tool --version *> $null
  if ($LASTEXITCODE -ne 0) { throw "[setup] FBX2glTF was downloaded but cannot execute: $Tool" }
  Write-Host "[setup] FBX2glTF runtime ready: $Tool"
}

Ensure-FBX2glTFRuntime

# Keep all generated native build products outside the source directories.
$BuildsRoot = $BuildsRoot
New-Item -ItemType Directory -Force -Path $BuildsRoot | Out-Null
$CinterSteamRoot = Join-Path (Split-Path -Parent $RepoRoot) "CinterSteam"
$LegacyDerivedData = Join-Path $CinterSteamRoot "DerivedData"
$TargetDerivedData = Join-Path $BuildsRoot "DerivedData"
$LegacyWin64 = Join-Path $CinterSteamRoot "win64"
$TargetWin64 = Join-Path $BuildsRoot "win64"
if ((Test-Path -LiteralPath $LegacyDerivedData) -and -not (Test-Path -LiteralPath $TargetDerivedData)) {
  Write-Host "[setup] Moving legacy Xcode DerivedData: $LegacyDerivedData -> $TargetDerivedData"
  Move-Item -LiteralPath $LegacyDerivedData -Destination $TargetDerivedData
}
if ((Test-Path -LiteralPath $LegacyWin64) -and -not (Test-Path -LiteralPath $TargetWin64)) {
  Write-Host "[setup] Moving legacy Windows output: $LegacyWin64 -> $TargetWin64"
  Move-Item -LiteralPath $LegacyWin64 -Destination $TargetWin64
}

if ((-not (Test-Path -LiteralPath $VenvDir)) -and (Test-Path -LiteralPath $LegacyVenvDir)) {
  New-Item -ItemType Directory -Force -Path ($BuildsRoot) | Out-Null
  Write-Host "[setup] Moving legacy venv out of source: $LegacyVenvDir -> $VenvDir"
  Move-Item -LiteralPath $LegacyVenvDir -Destination $VenvDir
}

if (-not (Test-Path -LiteralPath $ServerDir)) {
  throw "[setup] CinterForgeServer not found: $ServerDir"
}

if (-not (Get-Command pyenv -ErrorAction SilentlyContinue)) {
  Write-Host "[setup] pyenv not found. Installing pyenv-win..."
  $installer = Join-Path $env:TEMP "install-pyenv-win.ps1"
  Invoke-WebRequest -UseBasicParsing -Uri "https://raw.githubusercontent.com/pyenv-win/pyenv-win/master/pyenv-win/install-pyenv-win.ps1" -OutFile $installer
  & $installer
  Refresh-Path
}

try {
  $null = pyenv versions
} catch {
  throw "[setup] pyenv installed but not working in this shell. Close/reopen PowerShell and run setup again."
}

Write-Host "[setup] Installing Python $PythonVersion (if needed)..."
pyenv install -s $PythonVersion | Out-Null

Write-Host "[setup] Setting pyenv local to $PythonVersion in CinterForge repo + CinterForgeServer..."
Push-Location $RepoRoot
try { pyenv local $PythonVersion | Out-Null } finally { Pop-Location }

Push-Location $ServerDir
try { pyenv local $PythonVersion | Out-Null } finally { Pop-Location }

if (-not (Test-Path -LiteralPath $VenvDir)) {
  Write-Host "[setup] Creating venv: $VenvDir"
  Push-Location $ServerDir
  try { New-Item -ItemType Directory -Force -Path ($BuildsRoot) | Out-Null; pyenv exec python -m venv $VenvDir } finally { Pop-Location }
} else {
  Write-Host "[setup] venv already exists: $VenvDir"
}

$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path -LiteralPath $VenvPython)) {
  throw "[setup] venv python not found: $VenvPython"
}

& $VenvPython --version
Write-Host "[setup] Venv python: $VenvPython"

Write-Host "[setup] Upgrading pip/setuptools in venv..."
& $VenvPython -m pip install --disable-pip-version-check --progress-bar on --upgrade pip setuptools --prefer-binary --upgrade-strategy only-if-needed
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

function Test-InteractiveFictionTarArchive {
  param([string] $Archive)
  if (-not $Archive -or -not (Test-Path -LiteralPath $Archive -PathType Leaf)) { return $false }
  $ProbeScript = @'
import sys
import tarfile
try:
    with tarfile.open(sys.argv[1], "r:gz") as archive:
        archive.getmembers()
except Exception:
    raise SystemExit(1)
raise SystemExit(0)
'@
  $ProbeScriptPath = Join-Path $env:TEMP ("cinterforge-if-tar-probe-" + [Guid]::NewGuid().ToString("N") + ".py")
  try {
    [System.IO.File]::WriteAllText($ProbeScriptPath, $ProbeScript, (New-Object System.Text.UTF8Encoding($false)))
    & $VenvPython $ProbeScriptPath $Archive
    return ($LASTEXITCODE -eq 0)
  } finally {
    Remove-Item -LiteralPath $ProbeScriptPath -Force -ErrorAction SilentlyContinue
  }
}

# Retired global helper Ensure-InteractiveFictionMaintainerGraphviz; owner: CinterForgeWebApp/tools/web_lifecycle/ifplayer/legacy_if_functions.ps1

function Test-InteractiveFictionStarterPack {
  param([string] $Root)

  # Keep one product validator across maintainer packaging, macOS setup, and
  # Windows setup.  The previous PowerShell reimplementation could reject a
  # perfectly valid tar extraction even though build_if_product_bundle.py had
  # validated the exact same product before publishing it.  In particular that
  # made Windows report the correct top-level wrapper and then reject its
  # contents without saying which contract failed.
  $Builder = Join-Path $ScriptDir "interactiveFiction/build_if_product_bundle.py"
  $script:LastIFStarterValidationDetail = ""
  if (-not (Test-Path -LiteralPath $Root -PathType Container)) {
    $script:LastIFStarterValidationDetail = "product root does not exist: $Root"
    return $false
  }
  if (-not (Test-Path -LiteralPath $Builder -PathType Leaf)) {
    $script:LastIFStarterValidationDetail = "canonical Starter Pack validator is unavailable: $Builder"
    return $false
  }

  $ValidationOutput = @(& $VenvPython $Builder --root $Root --validate-only 2>&1 | ForEach-Object { [string]$_ })
  if ($LASTEXITCODE -eq 0) {
    return $true
  }
  $script:LastIFStarterValidationDetail = ($ValidationOutput -join [Environment]::NewLine).Trim()
  if (-not $script:LastIFStarterValidationDetail) {
    $script:LastIFStarterValidationDetail = "canonical Starter Pack validator exited with code $LASTEXITCODE"
  }
  return $false
}

# Retired global helper Ensure-InteractiveFictionStoryPacks; owner: CinterForgeWebApp/tools/web_lifecycle/ifplayer/legacy_if_functions.ps1

# Retired global helper Ensure-InteractiveFictionStarterPack; owner: CinterForgeWebApp/tools/web_lifecycle/ifplayer/legacy_if_functions.ps1

# Retired global helper Ensure-GenerativeModelsManifest; owner: CinterForgePlugins/pipeline/setup/models/legacy_native_model_functions.ps1


# Retired global helper Ensure-RawTemplateAssets; owner: CinterForgePlugins/pipeline/setup/legacy_source_functions.ps1


# Retired global helper Hydrate-TemplateOutputFromPackPayloads; owner: CinterForgeSteam/tools/legacy_consumer_pack_functions.ps1


# Retired global helper Sync-CinterForgePluginLayout; owner: CinterForgeSteam/tools/legacy_consumer_pack_functions.ps1

$Req = Join-Path $ServerDir "requirements.txt"
$DependencyMarker = Join-Path $VenvDir ".cinterforge_requirements.sha256"
$DependencyFingerprint = ""
if (Test-Path -LiteralPath $Req) {
  $RequirementBytes = [System.IO.File]::ReadAllBytes($Req)
  $PrefixBytes = [System.Text.Encoding]::UTF8.GetBytes("python=$PythonVersion`nwindows-directml=1.18.1`n")
  $Combined = New-Object byte[] ($PrefixBytes.Length + $RequirementBytes.Length)
  [Array]::Copy($PrefixBytes, 0, $Combined, 0, $PrefixBytes.Length)
  [Array]::Copy($RequirementBytes, 0, $Combined, $PrefixBytes.Length, $RequirementBytes.Length)
  $Sha = [System.Security.Cryptography.SHA256]::Create()
  try { $DependencyFingerprint = ([BitConverter]::ToString($Sha.ComputeHash($Combined))).Replace("-", "").ToLowerInvariant() }
  finally { $Sha.Dispose() }
}
$DependencyCurrent = $false
if ($DependencyFingerprint -and (Test-Path -LiteralPath $DependencyMarker)) {
  $DependencyCurrent = ((Get-Content -Raw -LiteralPath $DependencyMarker).Trim() -eq $DependencyFingerprint)
}
if ($DependencyCurrent) {
  foreach ($RequiredImport in @("objaverse", "huggingface_hub")) {
    & $VenvPython -c "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('$RequiredImport') is not None else 1)"
    if ($LASTEXITCODE -ne 0) {
      Write-Host "[setup] Required runtime Python module missing despite dependency marker: $RequiredImport; reinstalling requirements."
      $DependencyCurrent = $false
      break
    }
  }
}
if ($DependencyCurrent) {
  Write-Host "[setup] Python dependencies are current; skipping pip install."
} elseif (Test-Path -LiteralPath $Req) {
  Write-Host "[setup] Installing CinterForgeServer requirements.txt..."
  & $VenvPython -m pip install --disable-pip-version-check --progress-bar on -r $Req
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

  & $VenvPython -m pip uninstall -y onnxruntime onnxruntime-gpu onnxruntime-directml | Out-Null
  & $VenvPython -m pip install --quiet --no-deps onnxruntime-directml==1.18.1
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
  Set-Content -LiteralPath $DependencyMarker -Value $DependencyFingerprint -NoNewline
} else {
  Write-Warning "[setup] requirements.txt not found at $Req; skipping."
}

# Retired global helper Ensure-InteractiveFictionEditorCompiler; owner: CinterForgeWebApp/tools/web_lifecycle/ifplayer/legacy_if_functions.ps1

if ($UpdateData) {
  Ensure-InteractiveFictionMaintainerGraphviz
}
if (-not $UpdateData) {
  Ensure-InteractiveFictionStarterPack
}

# Keep setup-owned runtime assets current on Windows too. This mirrors the
# macOS product setup flow without putting generated inventory in plugin folders.
$CinterRoot = (Resolve-Path (Join-Path $RepoRoot "..")).Path
$ProductAssetSync = Join-Path $ScriptDir "orchestration/product_asset_sync.py"
if (Test-Path -LiteralPath $ProductAssetSync) {
  Write-Host "[setup] Downloading CinterForge runtime assets from product asset stores..."
  # Windows setup is a consumer path. It must stage the local Builds tree from
  # already-published product assets, but it must not publish/upload anything
  # merely because a developer or tester ran setup. Publishing stays with the
  # in-app finalize/update flow or an explicit product publish command.
  $ProductSyncArgs = @($ProductAssetSync, "download", "--repo-root", $RepoRoot, "--cinter-root", $CinterRoot)
  & $VenvPython @ProductSyncArgs
  if ($LASTEXITCODE -ne 0) { Write-Host "[setup] WARNING: product asset sync failed with exit code $LASTEXITCODE." }
} else {
  Write-Host "[setup] WARNING: product asset sync script not found: $ProductAssetSync"
}

# Product asset sync installs the platform-specific developer runtime. Validate
# compiler + native Graphviz only after that installation has completed.
Ensure-InteractiveFictionEditorCompiler

if ($IfOnly) {
  Write-Host "[setup] IF-only setup complete after installing published IF developer runtime; skipping unrelated registry, USDZ, template, RAG, Assistant, DLC, Pack, and site stages."
  Exit-SetupSuccess
}

# Retired global helper Invoke-CinterForgePackCloudflareSync; owner: CinterForgePlugins/pipeline/stage/legacy_pack_functions.ps1


# Retired global helper Update-CinterForgeDlcs; owner: CinterForgePlugins/pipeline/build/legacy_asset_functions.ps1

# Retired global helper Get-PublishedAssetInputsForUpdate; owner: CinterForgePlugins/pipeline/setup/legacy_source_functions.ps1

# Retired global helper Build-AssistantCatalog; owner: CinterForgePlugins/pipeline/setup/legacy_source_functions.ps1

# Retired global helper Ensure-InteractiveFictionToolchain; owner: CinterForgeWebApp/tools/web_lifecycle/ifplayer/legacy_if_functions.ps1


function Sync-SharedAssets {
  # Plain setup consumes the complete published product surface. product_asset_sync
  # setup-sync updates only missing/out-of-date Registry, USDZ, Examples, source/
  # generated Templates, template RAGs, Pack payload cards, and published product runtime inputs. Collaborative IF/game Assets are app-managed and excluded.
  $SyncScript = Join-Path $ScriptDir "orchestration/product_asset_sync.py"
  $ConfigPath = if ($env:CINTERFORGE_CONFIG_JSON) { $env:CINTERFORGE_CONFIG_JSON } else { Join-Path $HOME "dev\config.json" }
  $FallbackConfig = Join-Path $HOME "cfdev\config.json"
  if (-not (Test-Path -LiteralPath $ConfigPath -PathType Leaf) -and (Test-Path -LiteralPath $FallbackConfig -PathType Leaf)) {
    $ConfigPath = $FallbackConfig
  }
  if (-not (Test-Path -LiteralPath $SyncScript -PathType Leaf)) { throw "[setup] published product sync tool is missing: $SyncScript" }
  if (-not (Test-Path -LiteralPath $ConfigPath -PathType Leaf)) {
    Write-Warning "[setup] published product download skipped because product config is unavailable: $ConfigPath"
    return
  }
  Write-Host "[setup] Updating all published product inputs that are missing or out of date; collaborative IF/game Assets remain app-managed."
  $OldPythonPath = $env:PYTHONPATH
  try {
    $env:PYTHONPATH = "$ServerDir;$RepoRoot;$OldPythonPath"
    & $VenvPython -u $SyncScript setup-sync --repo-root $RepoRoot --config $ConfigPath
    if ($LASTEXITCODE -ne 0) { throw "[setup] published product sync failed with exit code $LASTEXITCODE." }
  } finally {
    $env:PYTHONPATH = $OldPythonPath
  }
}

# Retired composite Update-CinterForgeData; replaced by owner lifecycle phases.


# Retired global helper Ensure-ObjaverseIndex; owner: CinterForgeConverter/build/data/legacy_index_functions.ps1

# Retired global helper Ensure-PD12MMetadataCheckout; owner: CinterForgeConverter/build/data/legacy_index_functions.ps1

# Retired global helper Ensure-MixamoCheckout; owner: CinterForgeConverter/build/data/legacy_index_functions.ps1

# Retired global helper Ensure-IFPlayerAssetIndexes; owner: CinterForgeConverter/build/data/legacy_index_functions.ps1

# Retired global helper Refresh-InternalCinterCard; owner: CinterForgePlugins/pipeline/build/legacy_asset_functions.ps1

# Retired global helper Test-AssetInputDirty; owner: CinterForgePlugins/pipeline/build/legacy_asset_functions.ps1

# Retired global helper Save-AppliedAssetState; owner: CinterForgePlugins/pipeline/build/legacy_asset_functions.ps1

Get-PublishedAssetInputsForUpdate
if ($UpdateData) {
  Write-Host "[setup] Maintainer update-data: building/reusing finished Objaverse, PD12M, and Mixamo search databases for publication."
  Ensure-ObjaverseIndex
  Ensure-IFPlayerAssetIndexes
  Write-Host "[setup] Media-provider search indexes and Data Sources catalogs are owned by update_data_pipeline.py; Creative Suite setup/build/stage is separate."
} elseif ($UpdateAssets) {
  Write-Host "[setup] Asset-only mode: Objaverse, PD12M, and Mixamo index maintenance skipped."
} else {
  Write-Host "[setup] Consumer setup: Objaverse, PD12M, and Mixamo search databases are published product artifacts; local reconstruction skipped."
}
if (-not $UpdateData -and -not $UpdateRegistry -and -not $UpdateRags -and -not $UpdateCinter -and -not $GenerateBuildAssets -and -not $GenerateDlcs) {
  Sync-SharedAssets
} else {
  Write-Host "[setup] Shared Builds/InteractiveFiction/Assets consumer download skipped during maintainer update; existing local Assets are preserved."
}
Write-Host "[setup] === UPDATE-DATA STAGE: IF + Registry + RAG producers ==="
Update-CinterForgeData
if ($UpdateData) {
  $SearchSync = Join-Path $ScriptDir "orchestration/product_asset_sync.py"
  $SearchConfig = if ($env:CINTERFORGE_CONFIG_JSON) { $env:CINTERFORGE_CONFIG_JSON } elseif (Test-Path (Join-Path $HOME "dev\config.json")) { Join-Path $HOME "dev\config.json" } else { Join-Path $HOME "cfdev\config.json" }
  if (-not (Test-Path -LiteralPath $SearchConfig -PathType Leaf)) { throw "[setup] update-data cannot sync search databases because product config is missing: $SearchConfig" }
  Write-Host "[setup] Syncing finished search databases to Cloudflare after all update-data producers completed; unchanged objects are skipped."
  $OldUploadAllow = $env:CINTERFORGE_CLOUDFLARE_UPLOADS_ALLOWED
  $env:CINTERFORGE_CLOUDFLARE_UPLOADS_ALLOWED = "1"
  try {
    & $VenvPython -u $SearchSync publish-search-indexes --repo-root $RepoRoot --config $SearchConfig --allow-upload
    if ($LASTEXITCODE -ne 0) { throw "[setup] search database Cloudflare sync failed with exit code $LASTEXITCODE." }
  } finally { $env:CINTERFORGE_CLOUDFLARE_UPLOADS_ALLOWED = $OldUploadAllow }
}
Write-Host "[setup] === UPDATE-DATA STAGE: Assistant validation/staging ==="
Build-AssistantCatalog
Refresh-InternalCinterCard
# Prepare model assets during data maintenance only. Owning cards handle payloads.
$ModelPipeline = Join-Path $ScriptDir "creativeSuite\shared\model_pipeline.py"
if ($UpdateData) {
  if (-not (Test-Path -LiteralPath $ModelPipeline -PathType Leaf)) {
    throw "[setup] model catalog pipeline not found: $ModelPipeline"
  }
  Write-Host "[setup] === MODEL CATALOG: prepare Cinter Pleias Q4 only ==="
  & $VenvPython -u $ModelPipeline prepare --builds ($BuildsRoot)
  if ($LASTEXITCODE -ne 0) {
    throw "[setup] model catalog preparation failed with exit code $LASTEXITCODE."
  }
}
Write-Host "[setup] === UPDATE-DATA STAGE: explicit legacy DLC dirty evaluation ==="
Update-CinterForgeDlcs
Write-Host "[setup] === UPDATE-DATA STAGE: generated asset dirty evaluation ==="
Test-AssetInputDirty

# Data-producing maintenance commands stop here. --update-assets is the only
# command that consumes their outputs and rebuilds generated templates/Packs.
if ($UpdateRegistry -and -not $UpdateData -and -not $UpdateRags -and -not $GenerateDlcs -and -not $GenerateBuildAssets) {
  Write-Host "[setup] Registry-only mode complete; Registry outputs are ready for a later --update-assets run."
  Write-Host "[setup] Done."
  Exit-SetupSuccess
}
if ($GenerateDlcs -and -not $UpdateData -and -not $GenerateBuildAssets) {
  Write-Host "[setup] DLC-only mode complete; DLC/model outputs are ready for a later --update-assets run."
  Write-Host "[setup] Done."
  Exit-SetupSuccess
}
if ($UpdateCinter) {
  Write-Host "[setup] Cinter-only mode complete; forced Cinter RAG and CONV-CINTER card are current."
  Write-Host "[setup] Done."
  Exit-SetupSuccess
}
if ($UpdateRags -and -not $UpdateData -and -not $GenerateBuildAssets) {
  Write-Host "[setup] RAG-only mode complete; RAG outputs are ready for a later --update-assets run."
  Write-Host "[setup] Done."
  Exit-SetupSuccess
}

if ($UpdateData -and -not $UpdateAssets) {
  # --update-data prepares inputs; --update-assets owns generated templates, MODs,
  # and Pack archives. GenerateBuildAssets also controls earlier dirty evaluation.
  Write-Host "[setup] Update Data producer stage complete; generated Pack/template assets are deferred to --update-assets."
} elseif (-not $GenerateBuildAssets) {
  Write-Host "[setup] Build asset generation skipped. Using existing/published Templates, MOD cards, Pack thumbnails, and Models payload cards."
  Write-Host "[setup] Maintainers can regenerate with --generate-assets/--update-assets or CINTERFORGE_GENERATE_BUILD_ASSETS=1."
} else {
  # Maintainer/source-authoring mode rebuilds Pack masters/archives only.
  # Setup/update-assets must never alter the live Debug install set under
  # Builds/Models; that directory is CinterSteam's installed-state authority.
  # Publishing/finalization stages Pack payload cards explicitly.
  # Assistant projects are validated/staged earlier in setup. Asset generation
  # then runs the production generator, whose final strict PSD/output parity audit
  # uses Builds/Manifest/assistant_template_sources.json as the common declaration
  # authority for both project-owned templates and Pack-owned producers such as
  # Agatha/Interactive Fiction.
  $Generator = Join-Path $ScriptDir "assets/generate_build_assets.py"
  if (-not (Test-Path -LiteralPath $Generator)) {
    throw "[setup] build asset generator not found: $Generator"
  } else {
    Write-Host "[setup] Build asset generation enabled by --generate-assets/--update-assets/CINTERFORGE_GENERATE_BUILD_ASSETS."
    Write-Host "[setup] Rebuilding dirty/missing assets from validated staged Assistant/template inputs..."
    # Keep producer diagnostics alongside generated manifests on every platform.
    $AssetManifestDir = Join-Path $BuildsRoot "Manifest"
    New-Item -ItemType Directory -Force -Path $AssetManifestDir | Out-Null
    $TempLog = Join-Path $AssetManifestDir ("generate_assets_setup_{0}.log" -f ([System.Guid]::NewGuid().ToString("N")))
    $OldPythonPath = $env:PYTHONPATH
    try {
      $env:PYTHONPATH = "$ServerDir;$RepoRoot;$OldPythonPath"
      $GeneratorArgs = @(
        $Generator,
        "--repo-root", $RepoRoot,
        "--cinter-root", (Split-Path -Parent $RepoRoot),
        "--skip-rags",
        "--skip-dlc-update",
        "--mode", "setup",
        "--write-pack-archives",
        "--stage-pack-payload-cards"
      )
      # Asset generation consumes the already-current Registry, DLC, RAG, and
      # template inputs. It never performs acquisition itself.
      if ($UpdateRegistry -and -not $GenerateDlcs) { $GeneratorArgs += "--skip-mods" }
      if ($AssetDirtySelectionFile -and (Test-Path -LiteralPath $AssetDirtySelectionFile)) {
        $GeneratorArgs += @("--dirty-items-file", $AssetDirtySelectionFile)
      } elseif ($RagDirtySelectionFile -and (Test-Path -LiteralPath $RagDirtySelectionFile)) {
        $GeneratorArgs += @("--dirty-items-file", $RagDirtySelectionFile)
      }
      if ($RepackAllAssets) {
        if (-not $AssetDirtySelectionFile -or -not (Test-Path -LiteralPath $AssetDirtySelectionFile)) {
          throw "[setup] full repack requires a resolved dirty target selection."
        }
        $RepackSelection = Get-Content -Raw -LiteralPath $AssetDirtySelectionFile | ConvertFrom-Json
        foreach ($TemplateName in @($RepackSelection.dirty_templates)) {
          if (-not [string]::IsNullOrWhiteSpace([string]$TemplateName)) {
            $GeneratorArgs += @("--force-template", [string]$TemplateName)
          }
        }
        Write-Host "[setup] Forcing PSD-to-JSON conversion and card payload reconstruction for every selected template."
      }
      Write-Host "[setup] Asset refresh is consuming current Registry, DLC, RAG, and template inputs; no acquisition will run here."
      & $VenvPython @GeneratorArgs 2>&1 | Tee-Object -FilePath $TempLog
      if ($LASTEXITCODE -ne 0) { throw "base asset priming failed; see $TempLog" }
      # setup/update-assets is not an installer. Preserve the existing Debug
      # install state exactly. If an earlier asset run recreated a payload that
      # is still quarantined by the native uninstall transaction, remove only
      # that exact live folder again. Folder identity is deterministic; no
      # fuzzy name or alias matching is used.
      $DeletedModelsRoot = Join-Path $BuildsRoot "Intermediates/DeletedDLCs/Models"
      $LiveModelsRoot = Join-Path $BuildsRoot "Models"
      if (Test-Path -LiteralPath $DeletedModelsRoot -PathType Container) {
        Get-ChildItem -LiteralPath $DeletedModelsRoot -Directory | ForEach-Object {
          $LiveFolder = Join-Path $LiveModelsRoot $_.Name
          if (Test-Path -LiteralPath $LiveFolder -PathType Container) {
            Remove-Item -LiteralPath $LiveFolder -Recurse -Force
            Write-Host "[setup] Restored native uninstall state; removed regenerated live payload: $LiveFolder"
          }
        }
      }

      $PackStage = Join-Path $ScriptDir "orchestration/stage_steam_packs.py"
      & $VenvPython $PackStage prepare --builds-root $BuildsRoot
      if ($LASTEXITCODE -ne 0) { throw "Final Pack preparation failed" }
      if ($UpdateAssets) {
        & $VenvPython (Join-Path $ScriptDir "assets/verify_update_assets.py") --builds-root $BuildsRoot --repo-root $RepoRoot --staged-only
        if ($LASTEXITCODE -ne 0) { throw "Canonical Pack catalog/staging verification failed" }
      }
      & $VenvPython $PackStage install --builds-root $BuildsRoot
      if ($LASTEXITCODE -ne 0) { throw "Steam Pack staging failed" }
      Write-Host "[setup] Final Pack cards generated and installed into Steam DLC/Packs. Log: $TempLog"
      Save-AppliedAssetState
    } finally {
      $env:PYTHONPATH = $OldPythonPath
    }
    $ChangedText = Select-String -Path $TempLog -Pattern "psd_to_json|removed stale template card|forcing rebuild" -Quiet
    if ($ChangedText) { $script:TemplateAssetsAdded += 1 }
    Write-Host "[setup] Runnable template/MOD/Pack/DLC baseline complete. Log: $TempLog"
  }
}




# An unchanged --update-assets run must still stage the existing final Packs.
# Dirty-input evaluation controls regeneration, not Steam installation.
if ($UpdateAssets -and -not $GenerateBuildAssets) {
  $PackStage = Join-Path $ScriptDir "orchestration/stage_steam_packs.py"
  Write-Host "[setup] Assets unchanged; preparing and staging existing final Packs into Steam."
  & $VenvPython $PackStage prepare --builds-root $BuildsRoot
  if ($LASTEXITCODE -ne 0) { throw "Final Pack preparation failed" }
  & $VenvPython (Join-Path $ScriptDir "assets/verify_update_assets.py") --builds-root $BuildsRoot --repo-root $RepoRoot --staged-only
  if ($LASTEXITCODE -ne 0) { throw "Canonical Pack catalog/staging verification failed" }
  & $VenvPython $PackStage install --builds-root $BuildsRoot
  if ($LASTEXITCODE -ne 0) { throw "Steam Pack staging failed" }
}

# Maintainer asset-producing commands end after their requested generation.
# Runtime cache staging and published Pack/MOD downloads belong only to plain
# setup, where the machine is consuming already-published products.
if ($UpdateData -or $AssetDirtyCheck) {
  if ($UpdateData) {
    Write-Host "[setup] Full data maintenance complete; stopping before runtime staging and consumer downloads."
  } else {
    Write-Host "[setup] Asset maintenance complete; stopping before runtime staging and consumer downloads."
  }
  Write-Host "[setup] Done."
  Exit-SetupSuccess
}

Sync-CinterForgePluginLayout

if ($UpdateRegistry -and -not $UpdateData -and -not $UpdateRags -and -not $GenerateDlcs) {
  Write-Host "[setup] Registry-only mode complete; skipping unrelated model inventory and Pack/MOD sync."
} elseif ($UpdateRags -and -not $UpdateData -and -not $GenerateBuildAssets) {
  Write-Host "[setup] RAG-only mode is clean; skipping unrelated model inventory and Pack/MOD sync."
} else {
  Ensure-GenerativeModelsManifest "setup"

  if ($SkipModels) {
    Write-Host "[setup] Model sync/generation skipped."
  }

  if ($GenerateBuildAssets) {
    Write-Host "[setup] Published Pack/MOD card sync skipped because build asset generation is enabled; using freshly staged local Pack archives and Models payload cards."
  } else {
    if ($SkipPackSync) {
      Write-Host "[setup] Published Pack/MOD card sync is optional and disabled for ordinary setup."
    } else {
      Write-Host "[setup] Optional published Pack/MOD card sync explicitly requested."
    }
    Invoke-CinterForgePackCloudflareSync "download-sync"
    $PackStage = Join-Path $ScriptDir "orchestration/stage_steam_packs.py"
    & $VenvPython $PackStage install --builds-root $BuildsRoot
    if ($LASTEXITCODE -ne 0) { throw "Steam Pack staging failed" }
  }
}

# Plain setup is a consumer path: after Pack payloads are staged/downloaded,
# materialize their embedded template cards into the build-time template output
# surface used by automation and developer tooling.
Hydrate-TemplateOutputFromPackPayloads

if ($SkipHugo) {
  Write-Host "[setup] Hugo site build skipped."
} else {
  $BuildSite = Join-Path $ScriptDir "build_site.ps1"
  if (Test-Path -LiteralPath $BuildSite) {
    & $BuildSite
    if ($LASTEXITCODE -ne 0) { Write-Host "[setup] WARNING: Hugo site build failed." }
  } else {
    Write-Host "[setup] Hugo site build skipped."
  }
}

Write-Host ""
if ($TemplateAssetsAdded -gt 0 -or $TemplateAssetsUpdated -gt 0) {
  Write-Host "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
  Write-Host "[setup] WARNING: setup rebuilt the installable Pack baseline in Builds/SteamPipe."
  Write-Host "[setup] WARNING: launch should unpack Templates from staged Pack payload cards."
  Write-Host "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
  Write-Host ""
}
if (-not $script:BuildsReportWritten) { Write-BuildsInventoryReport }
Write-Host "[setup] Done."
Write-Host "To activate this venv in the current shell:"
Write-Host "  . '$VenvDir\Scripts\Activate.ps1'"
Write-Host "Then run:"
Write-Host "  .\Cinter run"

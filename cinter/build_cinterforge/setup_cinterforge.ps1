[CmdletBinding(PositionalBinding=$true)]
param(
  [Parameter(ValueFromRemainingArguments=$true)]
  [string[]] $Args
)

# CinterForge developer bootstrap (Windows) - PowerShell 5.1 compatible.
#
# This script lives under:
#   CinterForgeServer\cinter\build_cinterforge\setup_cinterforge.ps1
#
# It bootstraps the standalone CinterForge repo only. Product-only work such as
# registry publishing, USD/USDZ Cloudflare sync, and internal content staging is
# intentionally owned by the parent Cinter wrapper.
#
# The virtual environment is stored outside source at Builds\cinterenv.
# Positional arguments are not interpreted as alternate venv names.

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

function Ensure-InteractiveFictionMaintainerGraphviz {
  Write-Host "[setup] Ensuring native Graphviz for Interactive Fiction --update-data."
  $MaintainerRoot = Join-Path $BuildsRoot "InteractiveFiction\MaintainerTools\InteractiveFiction"
  $DownloadRoot = Join-Path $MaintainerRoot "Downloads"
  $GraphvizDot = $null
  $GraphvizNeato = $null
  $ExistingDot = Get-Command dot.exe -ErrorAction SilentlyContinue
  if ($ExistingDot) {
    $Candidate = $ExistingDot.Source
    $CandidateNeato = Join-Path (Split-Path -Parent $Candidate) "neato.exe"
    if (Test-Path -LiteralPath $CandidateNeato -PathType Leaf) {
      $GraphvizDot = Get-Item -LiteralPath $Candidate
      $GraphvizNeato = $CandidateNeato
      Write-Host "[setup] Using existing developer Graphviz installation: $Candidate"
    }
  }

  if ($null -eq $GraphvizDot) {
    $Winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if ($Winget) {
      Write-Host "[setup] Installing Graphviz developer dependency with winget (Graphviz.Graphviz)..."
      # Keep native-process stdout out of PowerShell's success-output stream so
      # Graphviz installation diagnostics do not become setup pipeline output.
      $WingetOutput = & $Winget.Source install --id Graphviz.Graphviz -e --accept-package-agreements --accept-source-agreements --silent --disable-interactivity 2>&1
      $WingetExit = $LASTEXITCODE
      foreach ($Line in @($WingetOutput)) {
        if ($null -ne $Line -and ([string]$Line).Trim().Length -gt 0) {
          Write-Host ("[winget] " + [string]$Line)
        }
      }
      if ($WingetExit -ne 0) {
        Write-Host "[setup] winget Graphviz install returned exit code $WingetExit; checking whether Graphviz is already present."
      }

      # A just-installed package is not guaranteed to update this PowerShell
      # process' PATH. Locate dot.exe from the standard per-machine/per-user roots.
      $SearchRoots = @(
        $env:ProgramFiles,
        ${env:ProgramFiles(x86)},
        (Join-Path $env:LOCALAPPDATA "Programs")
      ) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Container) }
      foreach ($SearchRoot in $SearchRoots) {
        $DotFile = Get-ChildItem -LiteralPath $SearchRoot -Filter "dot.exe" -File -Recurse -ErrorAction SilentlyContinue |
          Where-Object { $_.FullName -match "Graphviz.*\\bin\\dot\.exe$" } |
          Select-Object -First 1
        if ($DotFile) {
          $CandidateNeato = Join-Path $DotFile.Directory.FullName "neato.exe"
          if (Test-Path -LiteralPath $CandidateNeato -PathType Leaf) {
            $GraphvizDot = $DotFile
            $GraphvizNeato = $CandidateNeato
            break
          }
        }
      }
    } else {
      Write-Host "[setup] winget is not available; falling back to Graphviz's official portable archive."
    }
  }

  # Robust fallback for maintainer images where winget is absent/disabled or the
  # package install cannot be discovered. The portable archive stays repo-local.
  if ($null -eq $GraphvizDot) {
    try {
      [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    } catch { }
    $GraphvizRoot = Join-Path $MaintainerRoot "Graphviz-15.1.1"
    $GraphvizZip = Join-Path $DownloadRoot "windows_10_cmake_Release_Graphviz-15.1.1-win64.zip"
    $GraphvizSha = "$GraphvizZip.sha256"
    $GraphvizUrl = "https://gitlab.com/api/v4/projects/4207231/packages/generic/graphviz-releases/15.1.1/windows_10_cmake_Release_Graphviz-15.1.1-win64.zip"
    $GraphvizShaUrl = "$GraphvizUrl.sha256"
    if (-not (Test-Path -LiteralPath $GraphvizZip -PathType Leaf)) {
      Write-Host "[setup] Downloading official portable Graphviz 15.1.1 Windows x64 archive..."
      Invoke-WebRequest -UseBasicParsing -Uri $GraphvizUrl -OutFile $GraphvizZip
    }
    if (-not (Test-Path -LiteralPath $GraphvizSha -PathType Leaf)) {
      Invoke-WebRequest -UseBasicParsing -Uri $GraphvizShaUrl -OutFile $GraphvizSha
    }
    $ExpectedGraphvizHash = ((Get-Content -Raw -LiteralPath $GraphvizSha).Trim() -split '\s+')[0].ToLowerInvariant()
    $ActualGraphvizHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $GraphvizZip).Hash.ToLowerInvariant()
    if (-not $ExpectedGraphvizHash -or $ExpectedGraphvizHash -notmatch '^[0-9a-f]{64}$') {
      throw "[setup] Graphviz release SHA-256 sidecar is invalid: $GraphvizSha"
    }
    if ($ActualGraphvizHash -ne $ExpectedGraphvizHash) {
      throw "[setup] Graphviz archive SHA-256 mismatch. expected=$ExpectedGraphvizHash actual=$ActualGraphvizHash"
    }
    $GraphvizDot = Get-ChildItem -LiteralPath $GraphvizRoot -Filter "dot.exe" -File -Recurse -ErrorAction SilentlyContinue | Where-Object { $_.Directory.Name -eq "bin" } | Select-Object -First 1
    if ($null -eq $GraphvizDot) {
      Remove-Item -LiteralPath $GraphvizRoot -Recurse -Force -ErrorAction SilentlyContinue
      New-Item -ItemType Directory -Force -Path $GraphvizRoot | Out-Null
      Expand-Archive -LiteralPath $GraphvizZip -DestinationPath $GraphvizRoot -Force
      $GraphvizDot = Get-ChildItem -LiteralPath $GraphvizRoot -Filter "dot.exe" -File -Recurse -ErrorAction SilentlyContinue | Where-Object { $_.Directory.Name -eq "bin" } | Select-Object -First 1
    }
    if ($null -eq $GraphvizDot) { throw "[setup] portable Graphviz archive did not contain bin\dot.exe under $GraphvizRoot." }
    $GraphvizNeato = Join-Path $GraphvizDot.Directory.FullName "neato.exe"
  }
  if ($null -eq $GraphvizDot -or -not (Test-Path -LiteralPath $GraphvizNeato -PathType Leaf)) {
    throw "[setup] Graphviz dot.exe/neato.exe could not be acquired for Interactive Fiction --update-data."
  }

  $env:CINTERFORGE_GRAPHVIZ_DOT = $GraphvizDot.FullName
  $env:CINTERFORGE_GRAPHVIZ_NEATO = $GraphvizNeato

  & $GraphvizDot.FullName -V *> $null
  if ($LASTEXITCODE -ne 0) { throw "[setup] acquired Graphviz dot.exe failed its version probe." }
  & $GraphvizNeato -V *> $null
  if ($LASTEXITCODE -ne 0) { throw "[setup] acquired Graphviz neato.exe failed its version probe." }

  Write-Host "[setup] Interactive Fiction maintainer Graphviz ready: $($GraphvizDot.FullName)"

}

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

function Ensure-InteractiveFictionStoryPacks {
  $StarterRoot = Join-Path $BuildsRoot "InteractiveFiction\Intermediates\Interactive Fiction Starter Pack"
  $PacksRoot = Join-Path $BuildsRoot "InteractiveFiction\Projects"
  $CacheRoot = Join-Path $BuildsRoot "InteractiveFiction\ToolBundles\InteractiveFictionStoryPacksDownload"
  $Installer = Join-Path $ScriptDir "interactiveFiction/build_if_story_pack_bundle.py"
  $CloudflareSync = Join-Path $ScriptDir "publishing/cloudflare_r2_sync.py"
  $BaseUrl = if ($env:CINTERFORGE_IF_STARTER_BUNDLE_BASE_URL) { $env:CINTERFORGE_IF_STARTER_BUNDLE_BASE_URL.TrimEnd('/') } else { "https://cdndev.ucreg.io/interactive-fiction" }
  if (-not (Test-Path -LiteralPath $Installer -PathType Leaf)) { throw "[setup] Interactive Fiction story Pack installer unavailable: $Installer" }
  Write-Host "[setup] Synchronizing independently published Interactive Fiction story Packs."
  $IfConfig = if ($env:CINTERFORGE_CONFIG_JSON) { $env:CINTERFORGE_CONFIG_JSON } elseif ($env:CINTERFORGE_CLOUDFLARE_CONFIG) { $env:CINTERFORGE_CLOUDFLARE_CONFIG } else { Join-Path $HOME "dev\config.json" }
  $IfFallbackConfig = Join-Path $HOME "cfdev\config.json"
  if (-not (Test-Path -LiteralPath $IfConfig -PathType Leaf) -and (Test-Path -LiteralPath $IfFallbackConfig -PathType Leaf)) { $IfConfig = $IfFallbackConfig }
  if ((Test-Path -LiteralPath $IfConfig -PathType Leaf) -and (Test-Path -LiteralPath $CloudflareSync -PathType Leaf)) {
    $IfProvider = if ($env:CINTERFORGE_IF_PUBLISH_PROVIDER) { $env:CINTERFORGE_IF_PUBLISH_PROVIDER } else { "cloudflare_r2_usdz" }
    $IfStoryPrefix = if ($env:CINTERFORGE_IF_STORY_PACK_PREFIX) { $env:CINTERFORGE_IF_STORY_PACK_PREFIX.Trim('/') } else { "interactive-fiction/story-packs" }
    Write-Host "[setup] Using authenticated product R2 manifest for Interactive Fiction story Packs."
    & $VenvPython -u $Installer install-r2 --config $IfConfig --provider $IfProvider --prefix $IfStoryPrefix --cache-root $CacheRoot --root $PacksRoot --starter-root $StarterRoot
    if ($LASTEXITCODE -ne 0) { throw "[setup] Interactive Fiction story Pack R2 synchronization failed with exit code $LASTEXITCODE." }
  } else {
    & $VenvPython -u $Installer install-remote --base-url "$BaseUrl/story-packs" --cache-root $CacheRoot --root $PacksRoot --starter-root $StarterRoot
  }
  if ($LASTEXITCODE -ne 0) { throw "[setup] Interactive Fiction story Pack synchronization failed with exit code $LASTEXITCODE." }
}

function Ensure-InteractiveFictionStarterPack {
  # Expanded generic Starter Pack plus independently versioned story deltas.
  # The historical monolithic Starter Pack bootstrap is not a setup input.
  # Maintainer update-data publishes the canonical generated Starter Pack under
  # Intermediates; do not validate the retired Packs location after that build.
  $Root = Join-Path $BuildsRoot "InteractiveFiction\Intermediates\Interactive Fiction Starter Pack"
  $BaseUrl = if ($env:CINTERFORGE_IF_STARTER_BUNDLE_BASE_URL) { $env:CINTERFORGE_IF_STARTER_BUNDLE_BASE_URL.TrimEnd('/') } else { "https://cdndev.ucreg.io/interactive-fiction" }
  $ResourceSync = Join-Path $ScriptDir "interactiveFiction/if_starter_resource_sync.py"
  $ResourceBase = "$BaseUrl/resources"
  $ResourceManifest = "$ResourceBase/resource_manifest.json"
  $Builder = Join-Path $ScriptDir "interactiveFiction/build_if_product_bundle.py"
  if (-not (Test-Path -LiteralPath $Builder -PathType Leaf) -or -not (Test-Path -LiteralPath $ResourceSync -PathType Leaf)) {
    throw "[setup] Interactive Fiction expanded-resource tools are unavailable."
  }

  if ($UpdateAssets) {
    Write-Host "[setup] Restaging packaged Graphviz WASM runtime into Interactive Fiction Starter Pack."
    & $VenvPython $Builder --root $Root --stage-shared-runtime --write-manifest *> $null
    if ($LASTEXITCODE -ne 0) { throw "[setup] Failed to restage packaged Graphviz WASM runtime into Interactive Fiction Starter Pack." }
  }
  if ($UpdateData -or $UpdateAssets) {
    if (Test-InteractiveFictionStarterPack $Root) { Write-Host "[setup] Interactive Fiction Starter Pack ready."; return }
    throw "[setup] maintainer update did not produce a complete Interactive Fiction Starter Pack."
  }

  Write-Host "[setup] Synchronizing expanded Interactive Fiction Starter Pack resources."
  $IfConfig = if ($env:CINTERFORGE_CONFIG_JSON) { $env:CINTERFORGE_CONFIG_JSON } elseif ($env:CINTERFORGE_CLOUDFLARE_CONFIG) { $env:CINTERFORGE_CLOUDFLARE_CONFIG } else { Join-Path $HOME "dev\config.json" }
  $IfFallbackConfig = Join-Path $HOME "cfdev\config.json"
  if (-not (Test-Path -LiteralPath $IfConfig -PathType Leaf) -and (Test-Path -LiteralPath $IfFallbackConfig -PathType Leaf)) { $IfConfig = $IfFallbackConfig }
  $IfProvider = if ($env:CINTERFORGE_IF_PUBLISH_PROVIDER) { $env:CINTERFORGE_IF_PUBLISH_PROVIDER } else { "cloudflare_r2_usdz" }
  $IfResourcePrefix = if ($env:CINTERFORGE_IF_STARTER_RESOURCE_PREFIX) { $env:CINTERFORGE_IF_STARTER_RESOURCE_PREFIX.Trim('/') } else { "interactive-fiction/resources" }
  if (Test-Path -LiteralPath $IfConfig -PathType Leaf) {
    & $VenvPython $ResourceSync install --root $Root --manifest $ResourceManifest --base-url $ResourceBase --r2-config $IfConfig --r2-provider $IfProvider --r2-prefix $IfResourcePrefix
  } else {
    & $VenvPython $ResourceSync install --root $Root --manifest $ResourceManifest --base-url $ResourceBase
  }
  if ($LASTEXITCODE -eq 0 -and (Test-InteractiveFictionStarterPack $Root)) { Write-Host "[setup] Interactive Fiction Starter Pack resources synchronized."; Ensure-InteractiveFictionStoryPacks; return }
  if (Test-InteractiveFictionStarterPack $Root) { Write-Warning "IF resource sync was unavailable; preserving already-valid local Starter Pack."; Ensure-InteractiveFictionStoryPacks; return }
  throw "[setup] expanded Interactive Fiction resources are unavailable or incomplete; no monolithic bundle fallback exists."
}

function Ensure-GenerativeModelsManifest {
  param([string] $Reason)

  $RuntimeManifest = Join-Path $BuildsRoot "Templates\generative_models.json"
  $SourceManifest = Join-Path $RepoRoot "CinterForgeWebApp\data\generative_models.json"
  $DlcPipeline = Join-Path $ScriptDir "dlc\cinterforge_build_all_dlc.ps1"

  Write-Host "[setup] Ensuring app model inventory ($Reason)..."
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $RuntimeManifest) | Out-Null

  if (Test-Path -LiteralPath $SourceManifest) {
    Copy-Item -LiteralPath $SourceManifest -Destination $RuntimeManifest -Force
    Write-Host "[setup] Staged model inventory: $SourceManifest -> $RuntimeManifest"
    return
  }

  if ($SkipModels) {
    Write-Host "[setup] WARNING: model inventory missing and model sync is skipped: $RuntimeManifest"
    return
  }

  if (Test-Path -LiteralPath $DlcPipeline) {
    Write-Host "[setup] Source model inventory not found; generating via DLC manifest pipeline..."
    & powershell -ExecutionPolicy Bypass -File $DlcPipeline --manifest-only
    if ($LASTEXITCODE -ne 0) { Write-Host "[setup] WARNING: DLC/model manifest generation failed with exit code $LASTEXITCODE." }
  } else {
    Write-Host "[setup] WARNING: DLC pipeline script not found: $DlcPipeline"
  }

  if (-not (Test-Path -LiteralPath $RuntimeManifest)) {
    throw "[setup] missing runtime model inventory after setup: $RuntimeManifest. Run the model/DLC manifest step or restore CinterForgeWebApp\data\generative_models.json, then rerun setup."
  }

  Write-Host "[setup] Runtime model inventory ready: $RuntimeManifest"
}


function Ensure-RawTemplateAssets {
  $SourceRoot = Join-Path $RepoRoot "CinterForgePlugins\Templates"
  $DestRoot = Join-Path $BuildsRoot "Templates"

  if (-not (Test-Path -LiteralPath $SourceRoot)) {
    Write-Host "[setup] WARNING: template source folder not found; Builds/Templates cannot be refreshed: $SourceRoot"
    return
  }

  New-Item -ItemType Directory -Force -Path $DestRoot | Out-Null
  Write-Host "[setup] Ensuring raw template assets: $SourceRoot -> $DestRoot"

  $SourceFiles = Get-ChildItem -LiteralPath $SourceRoot -Recurse -File -Force -ErrorAction SilentlyContinue
  foreach ($SourceFile in $SourceFiles) {
    $Relative = $SourceFile.FullName.Substring($SourceRoot.Length).TrimStart('\', '/')
    if ($Relative -match '(^|[\\/])\.DS_Store$') { continue }
    if ($Relative -match '(^|[\\/])__pycache__([\\/]|$)') { continue }
    if ($Relative -match '\.(pyc|pyo)$') { continue }

    $Dest = Join-Path $DestRoot $Relative
    $DestParent = Split-Path -Parent $Dest
    New-Item -ItemType Directory -Force -Path $DestParent | Out-Null

    if (-not (Test-Path -LiteralPath $Dest)) {
      Copy-Item -LiteralPath $SourceFile.FullName -Destination $Dest -Force
      $script:TemplateAssetsAdded += 1
      Write-Host "[setup] TEMPLATE added: Builds/Templates/$($Relative -replace '\\','/')"
      continue
    }

    # Setup owns only raw template-source synchronization. It compares bytes so
    # regenerated cards are never touched, while stale PSD/JS/RAG/source assets
    # are refreshed before the app automation renders final card artwork.
    $SourceHash = (Get-FileHash -LiteralPath $SourceFile.FullName -Algorithm SHA256).Hash
    $DestHash = (Get-FileHash -LiteralPath $Dest -Algorithm SHA256).Hash
    if ($SourceHash -ne $DestHash) {
      Copy-Item -LiteralPath $SourceFile.FullName -Destination $Dest -Force
      $script:TemplateAssetsUpdated += 1
      Write-Host "[setup] TEMPLATE updated: Builds/Templates/$($Relative -replace '\\','/')"
    } else {
      $script:TemplateAssetsUnchanged += 1
    }
  }

  Write-Host "[setup] Raw template assets ready: added=$TemplateAssetsAdded updated=$TemplateAssetsUpdated unchanged=$TemplateAssetsUnchanged"
}


function Hydrate-TemplateOutputFromPackPayloads {
  $Hydrator = Join-Path $ScriptDir "orchestration/hydrate_template_output.py"
  if (-not (Test-Path -LiteralPath $Hydrator -PathType Leaf)) {
    throw "[setup] template output hydrator not found: $Hydrator"
  }
  Write-Host "[setup] Hydrating Builds\Templates\Output from staged Pack payload cards."
  $OldPythonPath = $env:PYTHONPATH
  try {
    $env:PYTHONPATH = "$ServerDir;$RepoRoot;$OldPythonPath"
    & $VenvPython $Hydrator --repo-root $RepoRoot
    if ($LASTEXITCODE -ne 0) { throw "[setup] template output hydration failed with exit code $LASTEXITCODE." }
  } finally {
    $env:PYTHONPATH = $OldPythonPath
  }
}


function Sync-CinterForgePluginLayout {
  # Runtime PlugIns/Templates are derived from installed Pack payload cards at
  # launch.  After setup generated a new Pack baseline, remove any old unpacked
  # Templates cache so the app is forced to materialize the current templates
  # from the staged Pack payload cards instead of reading stale folders.
  $RuntimeTemplates = Join-Path $BuildsRoot "SteamPipe\PlugIns\Templates"
  if ($GenerateBuildAssets) {
    if (Test-Path -LiteralPath $RuntimeTemplates) {
      Remove-Item -Recurse -Force -LiteralPath $RuntimeTemplates
      Write-Host "[setup] Removed stale runtime PlugIns/Templates cache: $RuntimeTemplates"
    } else {
      Write-Host "[setup] Runtime PlugIns/Templates cache absent; launch will unpack from staged Pack payload cards."
    }
  } else {
    Write-Host "[setup] Using existing/published Models Pack payload cards; launch will derive DLC/PlugIns from installed Pack payload cards."
  }
}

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

function Ensure-InteractiveFictionEditorCompiler {
  if ($UpdateData) { return }

  # Ordinary consumer Setup must use the developer runtime prepared and published
  # by the Mac maintainer. Do not download compiler/toolchain inputs independently.
  $ToolRoot = Join-Path $BuildsRoot "InteractiveFiction\Tools"
  $InformHome = Join-Path $ToolRoot "Inform7"
  $Inform7 = Get-ChildItem -LiteralPath $InformHome -Filter "inform7.exe" -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
  $Inform6 = Get-ChildItem -LiteralPath $InformHome -Filter "inform6.exe" -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
  $Dot = Get-ChildItem -LiteralPath $ToolRoot -Filter "dot.exe" -File -Recurse -ErrorAction SilentlyContinue | Where-Object { $_.Directory.Name -eq "bin" } | Select-Object -First 1
  $Neato = if ($Dot) { Join-Path $Dot.Directory.FullName "neato.exe" } else { $null }
  if ($null -eq $Inform7 -or $null -eq $Inform6) {
    throw "[setup] Published Windows developer runtime is missing Inform 6/7 under $InformHome. Run Publish on the Mac maintainer before consumer Setup."
  }
  if ($null -eq $Dot -or -not (Test-Path -LiteralPath $Neato -PathType Leaf)) {
    throw "[setup] Published Windows developer runtime is missing Graphviz dot.exe/neato.exe under $ToolRoot. Run Publish on the Mac maintainer before consumer Setup."
  }
  $env:CINTERFORGE_INFORM_HOME = $InformHome
  $env:CINTERFORGE_INFORM6 = $Inform6.FullName
  $env:CINTERFORGE_GRAPHVIZ_DOT = $Dot.FullName
  $env:CINTERFORGE_GRAPHVIZ_NEATO = $Neato
  Write-Host "[setup] Published Interactive Fiction Editor toolchain ready: $ToolRoot"
}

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

function Invoke-CinterForgePackCloudflareSync {
  param([string] $Mode)

  if ($SkipPackSync) {
    Write-Host "[setup] Optional Pack/MOD Cloudflare sync skipped. Use --sync-packs to refresh published Pack cards."
    return
  }

  $SyncScript = Join-Path $ScriptDir "publishing/cloudflare_r2_sync.py"
  $Provider = if ($env:CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER) { $env:CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER } else { "cloudflare_r2_usdz" }
  $Prefix = if ($env:CINTERFORGE_PACKS_CLOUDFLARE_PREFIX) { $env:CINTERFORGE_PACKS_CLOUDFLARE_PREFIX } else { "packs" }
  $Config = if ($env:CINTERFORGE_CLOUDFLARE_CONFIG) { $env:CINTERFORGE_CLOUDFLARE_CONFIG } else { Join-Path $HOME "dev\config.json" }
  $PacksDir = Join-Path $BuildsRoot "SteamPipe\Packs"

  if (-not (Test-Path -LiteralPath $SyncScript)) {
    Write-Host "[setup] WARNING: Cloudflare sync script not found: $SyncScript"
    return
  }
  if ($Mode -eq "upload-sync") {
    Write-Host "[setup] WARNING: Pack Cloudflare upload requested but refused; setup is download-only."
    return
  }

  New-Item -ItemType Directory -Force -Path $PacksDir | Out-Null
  Write-Host "[setup] Cloudflare $Mode Packs: provider=$Provider prefix=$Prefix local=$PacksDir"
  $OldPythonPath = $env:PYTHONPATH
  try {
    $env:PYTHONPATH = "$ServerDir;$RepoRoot;$OldPythonPath"
    $SyncArgs = @($SyncScript, $Mode, "--config", $Config, "--provider", $Provider, "--prefix", $Prefix, "--local", $PacksDir, "--extension", ".jpg")
    if ($Mode -eq "upload-sync") { $SyncArgs += "--no-delete" }
    & $VenvPython @SyncArgs
    if ($LASTEXITCODE -ne 0) { Write-Host "[setup] WARNING: Pack Cloudflare $Mode failed; keeping local Packs folder as-is." }
  } finally {
    $env:PYTHONPATH = $OldPythonPath
    $global:LASTEXITCODE = 0
  }
}


function Update-CinterForgeDlcs {
  if (-not $GenerateDlcs) {
    Write-Host "[setup] DLC/model update skipped. Use .\Cinter setup --update-dlcs to download, plan, and bake DLC model inputs."
    return
  }

  $Pipeline = Join-Path $ScriptDir "dlc\cinterforge_build_all_dlc.ps1"
  if (-not (Test-Path -LiteralPath $Pipeline)) { throw "[setup] DLC build pipeline not found: $Pipeline" }

  $StateTool = Join-Path $ScriptDir "dlc\compute_dlc_state.py"
  $StateDir = Join-Path $BuildsRoot "Intermediates\Dirty\DLC"
  $CurrentStatePath = Join-Path $StateDir "current_inputs.json"
  $AppliedStatePath = Join-Path $StateDir "applied_inputs.json"
  $CurrentDigest = ""
  $AppliedDigest = ""
  $OutputsComplete = (Test-Path -LiteralPath (Join-Path $BuildsRoot "Models\cinterforge_dlcs.json")) -and
                     (Test-Path -LiteralPath (Join-Path $BuildsRoot "SteamPipe\PlugIns\generative_models.json"))

  if (Test-Path -LiteralPath $StateTool) {
    & $VenvPython $StateTool --repo-root $RepoRoot --output $CurrentStatePath
    if ($LASTEXITCODE -ne 0) { throw "[setup] failed to compute current DLC input state." }
    $CurrentDigest = [string]((Get-Content -Raw -LiteralPath $CurrentStatePath | ConvertFrom-Json).digest)
    if (Test-Path -LiteralPath $AppliedStatePath) {
      $AppliedDigest = [string]((Get-Content -Raw -LiteralPath $AppliedStatePath | ConvertFrom-Json).digest)
    }
  }

  if ($UpdateData -and $CurrentDigest -and ($CurrentDigest -eq $AppliedDigest) -and $OutputsComplete) {
    Write-Host "[setup] DLC inputs unchanged and required manifests are complete; skipped DLC acquisition and ONNX pipeline."
    return
  }

  Write-Host "[setup] DLC/model update enabled by --generate-dlcs/--update-dlcs."
  Write-Host "[setup] Running download, ONNX bake-plan generation, and bake/export pipeline..."
  & powershell -ExecutionPolicy Bypass -File $Pipeline --skip-cinter-construction
  if ($LASTEXITCODE -ne 0) { throw "[setup] DLC/model update failed with exit code $LASTEXITCODE." }

  if (Test-Path -LiteralPath $StateTool) {
    & $VenvPython $StateTool --repo-root $RepoRoot --output $CurrentStatePath
    if ($LASTEXITCODE -ne 0) { throw "[setup] failed to record current DLC state." }
    New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
    Copy-Item -Force -LiteralPath $CurrentStatePath -Destination $AppliedStatePath
    Write-Host "[setup] Recorded successful DLC producer input state: $AppliedStatePath"
  }
}

function Get-PublishedAssetInputsForUpdate {
  if (-not $AssetDirtyCheck) { return }

  # Maintainer --update-data is the producer. Do not download the previously
  # published source-template/RAG outputs back into transient intermediates.
  # Refresh only genuine external authoring sources before dirty evaluation.
  if ($UpdateData) {
    Write-Host "[setup] Maintainer update-data: published source-template/RAG download skipped; refreshing external authoring sources only."
    $externalAssistantSync = Join-Path $ScriptDir "external/external_assistant_sources.py"
    if (-not (Test-Path -LiteralPath $externalAssistantSync -PathType Leaf)) {
      throw "[setup] update-data requires the external Assistant source synchronizer: $externalAssistantSync"
    }
    $externalTemplateSync = Join-Path $ScriptDir "external/external_template_sources.py"
    if (-not (Test-Path -LiteralPath $externalTemplateSync -PathType Leaf)) {
      throw "[setup] update-data requires the external template source synchronizer: $externalTemplateSync"
    }
    & $VenvPython -u $externalAssistantSync --repo-root $RepoRoot
    if ($LASTEXITCODE -ne 0) { throw "[setup] external Assistant project sync failed with exit code $LASTEXITCODE" }
    & $VenvPython -u $externalTemplateSync --repo-root $RepoRoot
    if ($LASTEXITCODE -ne 0) { throw "[setup] external Assistant template sync failed with exit code $LASTEXITCODE" }
    return
  }

  # --update-assets consumes local producer outputs and local template edits.
  # Never replace them with previously published RAG/template archives.
  if ($UpdateAssets) {
    $externalTemplateSync = Join-Path $ScriptDir "external/external_template_sources.py"
    if (-not (Test-Path -LiteralPath $externalTemplateSync -PathType Leaf)) {
      throw "[setup] update-assets requires the external template source synchronizer: $externalTemplateSync"
    }
    Write-Host "[setup] Asset-only mode: refreshing external template mirrors; published input download skipped."
    & $VenvPython -u $externalTemplateSync --repo-root $RepoRoot
    if ($LASTEXITCODE -ne 0) { throw "[setup] external Assistant template sync failed with exit code $LASTEXITCODE" }
    return
  }

  $syncScript = Join-Path $ScriptDir "orchestration/product_asset_sync.py"
  $configPath = $env:CINTERFORGE_CONFIG_JSON
  if (-not $configPath) { $configPath = Join-Path $HOME "dev\config.json" }
  if (-not (Test-Path -LiteralPath $configPath)) {
    $fallback = Join-Path $HOME "cfdev\config.json"
    if (Test-Path -LiteralPath $fallback) { $configPath = $fallback }
  }
  if (-not (Test-Path -LiteralPath $syncScript)) {
    throw "[setup] Published asset-input sync tool is missing: $syncScript"
  }
  if (-not (Test-Path -LiteralPath $configPath)) {
    throw "[setup] --update-assets requires the internal product config to retrieve published source templates and RAGs: $configPath"
  }

  $externalAssistantSync = Join-Path $ScriptDir "external/external_assistant_sources.py"
  if (-not (Test-Path -LiteralPath $externalAssistantSync -PathType Leaf)) {
    throw "[setup] external Assistant project sync tool is missing: $externalAssistantSync"
  }
  Write-Host "[setup] Resolving externally-authored Assistant projects before published asset staging."
  & $VenvPython -u $externalAssistantSync --repo-root $RepoRoot
  if ($LASTEXITCODE -ne 0) {
    throw "[setup] external Assistant project sync failed with exit code $LASTEXITCODE"
  }

  Write-Host "[setup] Retrieving and staging the latest published source templates and generated RAGs before asset evaluation."
  & $VenvPython $syncScript download --repo-root $RepoRoot --config $configPath --only-asset-inputs --skip-pack-payloads
  if ($LASTEXITCODE -ne 0) {
    throw "[setup] Published source template/RAG retrieval/staging failed with exit code $LASTEXITCODE"
  }

  $externalTemplateSync = Join-Path $ScriptDir "external/external_template_sources.py"
  if (-not (Test-Path -LiteralPath $externalTemplateSync -PathType Leaf)) {
    throw "[setup] external Assistant template sync tool is missing: $externalTemplateSync"
  }
  Write-Host "[setup] Resolving externally-authored Assistant templates before dirty evaluation."
  & $VenvPython -u $externalTemplateSync --repo-root $RepoRoot
  if ($LASTEXITCODE -ne 0) {
    throw "[setup] external Assistant template sync failed with exit code $LASTEXITCODE"
  }

  Write-Host "[setup] Published and external source templates plus generated RAGs verified and staged before dirty evaluation; Cinter RAG and authoritative CraftMaster RAG source folders were left untouched."
}

function Build-AssistantCatalog {
  $AssistantRoot = Join-Path $RepoRoot "CinterForgePlugins\Assistants"
  $Builder = Join-Path $RepoRoot "CinterForgePlugins\Tools\build_assistant.py"
  $Catalog = Join-Path $BuildsRoot "Assistants\assistant_catalog.json"

  if (-not (Test-Path -LiteralPath $Builder -PathType Leaf)) {
    throw "[setup] Assistant catalog builder not found: $Builder"
  }
  if (-not (Test-Path -LiteralPath $AssistantRoot -PathType Container)) {
    throw "[setup] Assistant project root not found: $AssistantRoot"
  }

  Write-Host "[setup] Validating and staging all Assistant projects."
  $PreviousPythonPath = $env:PYTHONPATH
  $CommonPythonPath = Join-Path $ScriptDir "common"
  try {
    if ([string]::IsNullOrWhiteSpace($PreviousPythonPath)) {
      $env:PYTHONPATH = $CommonPythonPath
    } else {
      $env:PYTHONPATH = "$CommonPythonPath$([IO.Path]::PathSeparator)$PreviousPythonPath"
    }

    & $VenvPython -u $Builder $AssistantRoot --repo-root $RepoRoot --all --clean
    if ($LASTEXITCODE -ne 0) {
      throw "[setup] Assistant catalog build failed with exit code $LASTEXITCODE"
    }
  } finally {
    $env:PYTHONPATH = $PreviousPythonPath
  }

  if (-not (Test-Path -LiteralPath $Catalog -PathType Leaf)) {
    throw "[setup] Assistant catalog was not generated: $Catalog"
  }

  $CatalogData = Get-Content -Raw -LiteralPath $Catalog | ConvertFrom-Json
  $AssistantCount = if ($null -ne $CatalogData.assistant_count) { [int]$CatalogData.assistant_count } else { @($CatalogData.assistants).Count }
  $PackCount = if ($null -ne $CatalogData.pack_count) { [int]$CatalogData.pack_count } else { 0 }
  $TemplateCount = if ($null -ne $CatalogData.template_count) { [int]$CatalogData.template_count } else { 0 }
  Write-Host "[setup] Assistant catalog current: $Catalog (assistants=$AssistantCount packs=$PackCount templates=$TemplateCount)"
}

function Ensure-InteractiveFictionToolchain {
  if (-not $UpdateData) { return }

  Write-Host "[setup] Ensuring Interactive Fiction maintainer toolchain for --update-data."
  $ToolRoot = Join-Path $BuildsRoot "InteractiveFiction\Tools"
  $ToolBin = Join-Path $ToolRoot "bin"
  New-Item -ItemType Directory -Force -Path $ToolBin | Out-Null
  $env:CINTERFORGE_IF_TOOL_BIN = $ToolBin
  $env:Path = "$ToolBin;$env:Path"

  # Official Inform for Windows, installed silently into a repo-local maintainer
  # directory. This package contains both the Inform 7 and Inform 6 compilers.
  $InformHome = Join-Path $ToolRoot "Inform7"
  $Inform7 = Get-ChildItem -LiteralPath $InformHome -Filter "inform7.exe" -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
  $Inform6 = Get-ChildItem -LiteralPath $InformHome -Filter "inform6.exe" -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($null -eq $Inform7 -or $null -eq $Inform6) {
    $InformZip = Join-Path $ToolRoot "Inform_10_1_2_Windows.zip"
    $InformExtract = Join-Path $ToolRoot "InformInstaller"
    if (-not (Test-Path -LiteralPath $InformZip -PathType Leaf)) {
      Write-Host "[setup] Downloading official Inform 10.1.2 Windows toolchain..."
      Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/ganelson/inform/releases/download/v10.1.2/Inform_10_1_2_Windows.zip" -OutFile $InformZip
    }
    Remove-Item -LiteralPath $InformExtract -Recurse -Force -ErrorAction SilentlyContinue
    Expand-Archive -LiteralPath $InformZip -DestinationPath $InformExtract -Force
    $Installer = Get-ChildItem -LiteralPath $InformExtract -Filter "Inform_10_1_2_Windows.exe" -File -Recurse | Select-Object -First 1
    if ($null -eq $Installer) { throw "[setup] Inform archive did not contain Inform_10_1_2_Windows.exe." }
    New-Item -ItemType Directory -Force -Path $InformHome | Out-Null
    Write-Host "[setup] Installing official Inform toolchain repo-locally (silent)..."
    # NSIS requires /D= to be the final argument.
    $proc = Start-Process -FilePath $Installer.FullName -ArgumentList @("/S", "/D=$InformHome") -Wait -PassThru
    if ($proc.ExitCode -ne 0) { throw "[setup] Inform installer failed with exit code $($proc.ExitCode)." }
    $Inform7 = Get-ChildItem -LiteralPath $InformHome -Filter "inform7.exe" -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    $Inform6 = Get-ChildItem -LiteralPath $InformHome -Filter "inform6.exe" -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
  }
  if ($null -eq $Inform7 -or $null -eq $Inform6) { throw "[setup] Inform toolchain staging completed but inform7.exe/inform6.exe could not be found under $InformHome." }
  $env:CINTERFORGE_INFORM_HOME = $InformHome
  $env:CINTERFORGE_INFORM6 = $Inform6.FullName
  Write-Host "[setup] Inform 6/7 ready: $InformHome"

  # Native Graphviz is established only for this --update-data maintainer run.
  # Consumers never need or download this toolchain; IFPlayer uses Graphviz WASM.
  $DotPath = $env:CINTERFORGE_GRAPHVIZ_DOT
  $NeatoPath = $env:CINTERFORGE_GRAPHVIZ_NEATO
  foreach ($RequiredTool in @($DotPath, $NeatoPath)) {
    if (-not $RequiredTool -or -not (Test-Path -LiteralPath $RequiredTool -PathType Leaf)) {
      throw "[setup] Interactive Fiction runtime tool activation is incomplete before --update-data: $RequiredTool"
    }
  }
  & $DotPath -V *> $null
  if ($LASTEXITCODE -ne 0) { throw "[setup] activated Graphviz dot.exe failed validation." }
  & $NeatoPath -V *> $null
  if ($LASTEXITCODE -ne 0) { throw "[setup] activated Graphviz neato.exe failed validation." }
  Write-Host "[setup] Graphviz ready: $DotPath"

  # ZILF 1.8+ builds with the .NET 10 SDK. If dotnet is not already available,
  # stage the SDK under Builds rather than modifying the machine globally.
  $Dotnet = Get-Command dotnet -ErrorAction SilentlyContinue
  if ($null -eq $Dotnet) {
    $DotnetRoot = Join-Path $ToolRoot "dotnet"
    $DotnetExe = Join-Path $DotnetRoot "dotnet.exe"
    if (-not (Test-Path -LiteralPath $DotnetExe -PathType Leaf)) {
      $DotnetInstall = Join-Path $ToolRoot "dotnet-install.ps1"
      Write-Host "[setup] Staging repo-local .NET 10 SDK for ZILF..."
      Invoke-WebRequest -UseBasicParsing -Uri "https://dot.net/v1/dotnet-install.ps1" -OutFile $DotnetInstall
      & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $DotnetInstall -Channel 10.0 -InstallDir $DotnetRoot -NoPath
      if ($LASTEXITCODE -ne 0) { throw "[setup] repo-local .NET SDK installation failed with exit code $LASTEXITCODE." }
    }
    $env:Path = "$DotnetRoot;$env:Path"
    $Dotnet = Get-Command $DotnetExe -ErrorAction SilentlyContinue
  }
  if ($null -eq $Dotnet) { throw "[setup] .NET SDK is required to build ZILF and could not be staged." }
  $DotnetExePath = $Dotnet.Source

  $ZilfCmd = Join-Path $ToolBin "zilf.cmd"
  if (-not (Test-Path -LiteralPath $ZilfCmd -PathType Leaf)) {
    $Git = Get-Command git -ErrorAction SilentlyContinue
    if ($null -eq $Git) { throw "[setup] git is required to stage ZILF." }
    $ZilfSource = Join-Path $ToolRoot "zilf-src"
    if (-not (Test-Path -LiteralPath (Join-Path $ZilfSource ".git") -PathType Container)) {
      Write-Host "[setup] Cloning ZILF maintainer compiler..."
      Remove-Item -LiteralPath $ZilfSource -Recurse -Force -ErrorAction SilentlyContinue
      & $Git.Source clone --depth 1 https://github.com/taradinoc/zilf.git $ZilfSource
      if ($LASTEXITCODE -ne 0) { throw "[setup] ZILF clone failed with exit code $LASTEXITCODE." }
    }
    Write-Host "[setup] Building ZILF..."
    & $DotnetExePath build (Join-Path $ZilfSource "Zilf.sln") -c Release --nologo
    if ($LASTEXITCODE -ne 0) { throw "[setup] ZILF build failed with exit code $LASTEXITCODE." }
    $ZilfDll = Get-ChildItem -LiteralPath $ZilfSource -Filter "Zilf.dll" -File -Recurse | Where-Object { $_.FullName -match "\\bin\\Release\\" } | Select-Object -First 1
    if ($null -eq $ZilfDll) { throw "[setup] ZILF build completed but Zilf.dll was not found under $ZilfSource." }
    $wrapper = "@echo off`r`n`"$DotnetExePath`" `"$($ZilfDll.FullName)`" %*`r`n"
    Set-Content -LiteralPath $ZilfCmd -Value $wrapper -Encoding ASCII
  }
  $env:CINTERFORGE_ZILF = $ZilfCmd
  Write-Host "[setup] ZILF ready: $ZilfCmd"
  Write-Host "[setup] Interactive Fiction maintainer toolchain ready: Inform 6 + Inform 7 + ZILF + native Graphviz."
}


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

function Update-CinterForgeData {
  if (-not $UpdateData -and -not $UpdateRegistry -and -not $UpdateRags -and -not $UpdateCinter) {
    Write-Host "[setup] Maintainer data update skipped. Use --update-registry, --update-rags, or --update-data."
    return
  }

  if ($UpdateData) { Ensure-InteractiveFictionToolchain }

  $Pipeline = Join-Path $ScriptDir "orchestration/update_data_pipeline.py"
  if (-not (Test-Path -LiteralPath $Pipeline)) { throw "[setup] update_data_pipeline.py not found: $Pipeline" }

  $PipelineArgs = @("--repo-root", $RepoRoot, "--skip-acquisition", "--zmachine-backend", $ZMachineBackend)
  if ($UpdateData) { $PipelineArgs += "--prepare-builtin-models" }
  if (-not $UpdateData) { $PipelineArgs += "--skip-auxiliary-data" }
  if ($UpdateCinter) {
    Write-Host "[setup] Force-updating the internal Cinter RAG only."
    $PipelineArgs += @("--skip-registry", "--force-rags", "--rag-topics", "cinter")
  } else {
    if (-not $UpdateRegistry) { $PipelineArgs += "--skip-registry" }
    if (-not $UpdateRags) { $PipelineArgs += "--skip-rags" }
    if ($UpdateData) { Write-Host "[setup] Updating Registry data as the first stage of --update-data." }
    elseif ($UpdateRegistry -and $UpdateRags) { Write-Host "[setup] Updating Registry and all RAGs without source acquisition." }
    elseif ($UpdateRegistry) { Write-Host "[setup] Updating Registry only." }
    else { Write-Host "[setup] Updating all RAGs only." }
  }

  if ($UpdateImageSignatures) { $PipelineArgs += "--update-image-signatures" }
  if ($UpdateCardImages) { $PipelineArgs += "--update-card-images" }
  if ($BlockbenchOverride) {
    $PipelineArgs += "--blockbench-override"
    Write-Host "[setup] Blockbench override enabled; using existing/offline IF assets without refreshing Blockbench."
  }
  & $VenvPython -u $Pipeline @PipelineArgs
  if ($LASTEXITCODE -ne 0) { throw "[setup] data update failed with exit code $LASTEXITCODE." }

  if ($UpdateRags -and -not $UpdateData -and -not $UpdateCinter) {
    $RagReport = Join-Path $BuildsRoot "Intermediates\RAG\build_all_report.json"
    $Selector = Join-Path $ScriptDir "rag\select_dirty_rag_assets.py"
    $Selection = Join-Path $BuildsRoot "Intermediates\Dirty\RAG\dirty_assets.json"
    if ((Test-Path -LiteralPath $RagReport) -and (Test-Path -LiteralPath $Selector)) {
      & $VenvPython $Selector --repo-root $RepoRoot --report $RagReport --output $Selection | Out-Null
      if ($LASTEXITCODE -ne 0) { throw "[setup] failed to determine dirty RAG-owned assets." }
      $script:RagDirtySelectionFile = $Selection
      $DirtySelection = Get-Content -Raw -LiteralPath $Selection | ConvertFrom-Json
      $DirtyCount = @($DirtySelection.dirty_templates).Count
      if ($DirtyCount -eq 0) {
        $script:GenerateBuildAssets = $false
        $script:AutoAssetRefresh = $false
        Write-Host "[setup] All RAG topics are clean; skipping template and Pack regeneration."
      } else {
        Write-Host "[setup] Dirty RAG templates detected; only their owning templates/Packs will be refreshed."
      }
    }
  }
}


function Ensure-ObjaverseIndex {
  $Index = Join-Path $BuildsRoot "Databases\ObjaverseSearch\objaverse_index.db"
  if ((Test-Path -LiteralPath $Index -PathType Leaf) -and (Get-Item -LiteralPath $Index).Length -gt 4096) {
    Write-Host "[setup] Reusing existing Objaverse search index: $Index"
    return
  }
  $Builder = Join-Path $ScriptDir "indexing\build_objaverse_index.py"
  $Index = Join-Path $BuildsRoot "Databases\ObjaverseSearch\objaverse_index.db"
  if (-not (Test-Path -LiteralPath $Builder -PathType Leaf)) { throw "[setup] Objaverse index builder not found: $Builder" }
  Write-Host "[setup] Ensuring bundled Objaverse search index for IFPlayer F4."
  & $VenvPython -u $Builder
  if ($LASTEXITCODE -ne 0) { throw "[setup] Objaverse index build failed with exit code $LASTEXITCODE." }
  if (-not (Test-Path -LiteralPath $Index -PathType Leaf)) { throw "[setup] Objaverse index build did not produce: $Index" }
  $SizeMB = [Math]::Round((Get-Item -LiteralPath $Index).Length / 1MB, 1)
  Write-Host "[setup] Objaverse index ready: $Index ($SizeMB MB)"
}

function Ensure-PD12MMetadataCheckout {
  $Checkout = Join-Path $BuildsRoot "InteractiveFiction\MaintainerTools\PD12M\repo"
  $Revision = "cc777e23d7ec85bc1fb62f135b2305427917a88c"
  $Snapshot = Join-Path $ScriptDir "dlc\huggingface_snapshot_subset.py"
  if (-not (Test-Path -LiteralPath $Snapshot -PathType Leaf)) { throw "[setup] Hugging Face snapshot helper not found: $Snapshot" }
  New-Item -ItemType Directory -Force -Path $Checkout | Out-Null
  $Metadata = Join-Path $Checkout "metadata"
  $Files = if (Test-Path -LiteralPath $Metadata -PathType Container) { @(Get-ChildItem -LiteralPath $Metadata -Filter "pd12m.*.parquet" -File -ErrorAction SilentlyContinue) } else { @() }
  if ($Files.Count -ge 124) {
    Write-Host "[setup] Reusing existing PD12M metadata snapshot: $Metadata ($($Files.Count) parquet shards)"
  } else {
    $BrokenGit = Join-Path $Checkout ".git"
    if (Test-Path -LiteralPath $BrokenGit) { Remove-Item -LiteralPath $BrokenGit -Recurse -Force }
    Write-Host "[setup] Ensuring pinned PD12M metadata snapshot through the standard Hugging Face acquisition path."
    # huggingface_hub writes normal progress to stderr. Under Windows PowerShell
    # 5.1, redirecting that stream through 2>&1 promotes it to NativeCommandError
    # when the caller uses ErrorActionPreference=Stop. Match the Mac launcher:
    # let the native process own stdout/stderr and judge success by its exit code.
    & $VenvPython -u $Snapshot --repo-id "Spawning/PD12M" --repo-type dataset --revision $Revision --local-dir $Checkout --allow "metadata/*.parquet" --min-files 124
    $SnapshotExitCode = $LASTEXITCODE
    if ($SnapshotExitCode -ne 0) { throw "[setup] PD12M Hugging Face snapshot acquisition failed with exit code $SnapshotExitCode." }
    $Files = @(Get-ChildItem -LiteralPath $Metadata -Filter "pd12m.*.parquet" -File -ErrorAction Stop)
  }
  if ($Files.Count -lt 124) { throw "[setup] PD12M snapshot contains only $($Files.Count) metadata parquet files." }
  foreach ($File in $Files) {
    $Stream = [System.IO.File]::OpenRead($File.FullName)
    try {
      $Bytes = New-Object byte[] 4
      $Read = $Stream.Read($Bytes, 0, 4)
    } finally { $Stream.Dispose() }
    if ($Read -lt 4 -or [Text.Encoding]::ASCII.GetString($Bytes, 0, 4) -ne "PAR1") {
      throw "[setup] PD12M snapshot contains non-parquet payload bytes: $($File.FullName)"
    }
  }
  Write-Host "[setup] PD12M metadata snapshot ready: $Metadata ($($Files.Count) parquet shards)"
  return $Metadata
}

function Ensure-MixamoCheckout {
  $Checkout = Join-Path $BuildsRoot "InteractiveFiction\MaintainerTools\Mixamo\repo"
  $Snapshot = Join-Path $ScriptDir "dlc\huggingface_snapshot_subset.py"
  if (-not (Test-Path -LiteralPath $Snapshot -PathType Leaf)) { throw "[setup] Hugging Face snapshot helper not found: $Snapshot" }

  New-Item -ItemType Directory -Force -Path $Checkout | Out-Null
  $AnimationDir = Join-Path $Checkout "animation_motion"
  $CharacterDir = Join-Path $Checkout "character_refined_glb"
  $BrokenGit = Join-Path $Checkout ".git"
  if (Test-Path -LiteralPath $BrokenGit) {
    Write-Host "[setup] Removing legacy Mixamo Git metadata before snapshot acquisition."
    Remove-Item -LiteralPath $BrokenGit -Recurse -Force -ErrorAction SilentlyContinue
  }

  Write-Host "[setup] Ensuring Mixamo animation + character snapshot through the standard Hugging Face acquisition path."
  $SnapshotArgs = @(
    "-u", $Snapshot,
    "--repo-id", "Linzhan/Mixamo-Animations-Characters",
    "--repo-type", "dataset",
    "--revision", "main",
    "--local-dir", $Checkout,
    "--allow", "animation_motion/*.fbx",
    "--allow", "character_refined_glb/*.glb",
    "--allow", "characters.csv",
    "--allow", "animation_motion_frames.json",
    "--allow", "animation_motion_prompts.json",
    "--min-files", "2400",
    "--max-workers", "3"
  )
  & $VenvPython @SnapshotArgs | ForEach-Object { Write-Host $_ }
  $SnapshotExitCode = $LASTEXITCODE
  if ($SnapshotExitCode -ne 0) { throw "[setup] Mixamo Hugging Face snapshot acquisition failed with exit code $SnapshotExitCode." }

  $Animations = @(Get-ChildItem -LiteralPath $AnimationDir -Filter "*.fbx" -File -ErrorAction Stop)
  $Characters = @(Get-ChildItem -LiteralPath $CharacterDir -Filter "*.glb" -File -ErrorAction Stop)
  if ($Animations.Count -lt 2000) { throw "[setup] Mixamo snapshot has only $($Animations.Count) animations." }
  if ($Characters.Count -lt 50) { throw "[setup] Mixamo snapshot has only $($Characters.Count) characters." }
  Write-Host "[setup] Mixamo snapshot ready: $($Animations.Count) animations, $($Characters.Count) characters."
  return $Checkout
}

function Ensure-IFPlayerAssetIndexes {
  $ExistingPd12m = Join-Path $BuildsRoot "Databases\PD12MSearch\pd12m_index.db"
  $ExistingMixamo = Join-Path $BuildsRoot "Databases\MixamoSearch\mixamo_index.db"
  $NeedPd12m = -not ((Test-Path -LiteralPath $ExistingPd12m -PathType Leaf) -and (Get-Item -LiteralPath $ExistingPd12m).Length -gt 4096)
  $NeedMixamo = -not ((Test-Path -LiteralPath $ExistingMixamo -PathType Leaf) -and (Get-Item -LiteralPath $ExistingMixamo).Length -gt 4096)
  if (-not $NeedPd12m -and -not $NeedMixamo) {
    Write-Host "[setup] Reusing existing PD12M and Mixamo search indexes; update-data builds only missing databases."
    return
  }
  $Pd12mBuilder = Join-Path $ScriptDir "pd12mSearch\build_pd12m_index.py"
  $Pd12mIndex = Join-Path $BuildsRoot "Databases\PD12MSearch\pd12m_index.db"
  $MixamoBuilder = Join-Path $ScriptDir "mixamoSearch\build_mixamo_index.py"
  $MixamoIndex = Join-Path $BuildsRoot "Databases\MixamoSearch\mixamo_index.db"
  if (-not (Test-Path -LiteralPath $Pd12mBuilder -PathType Leaf)) { throw "[setup] PD12M search-index builder not found: $Pd12mBuilder" }
  if (-not (Test-Path -LiteralPath $MixamoBuilder -PathType Leaf)) { throw "[setup] Mixamo search-index builder not found: $MixamoBuilder" }
  $Pd12mHelp = (& $VenvPython $Pd12mBuilder --help 2>&1 | Out-String)
  if ($Pd12mHelp -notmatch "--metadata-root") { throw "[setup] PD12M index builder is stale and does not support local snapshot input: $Pd12mBuilder" }
  if ($NeedPd12m) {
    $Pd12mMetadata = Ensure-PD12MMetadataCheckout
    Write-Host "[setup] PD12M search index is missing; building it once for publication."
    & $VenvPython -u $Pd12mBuilder --metadata-root $Pd12mMetadata
    if ($LASTEXITCODE -ne 0) { throw "[setup] PD12M search-index build failed with exit code $LASTEXITCODE." }
  } else { Write-Host "[setup] Reusing existing PD12M search index: $Pd12mIndex" }
  if (-not (Test-Path -LiteralPath $Pd12mIndex -PathType Leaf)) { throw "[setup] PD12M index build did not produce: $Pd12mIndex" }
  $Pd12mSizeMB = [Math]::Round((Get-Item -LiteralPath $Pd12mIndex).Length / 1MB, 1)
  Write-Host "[setup] PD12M image index ready: $Pd12mIndex ($Pd12mSizeMB MB)"
  if ($NeedMixamo) {
    $MixamoCheckout = Ensure-MixamoCheckout
    Write-Host "[setup] Mixamo search index is missing; building it once for publication."
    & $VenvPython -u $MixamoBuilder --repo $MixamoCheckout
    if ($LASTEXITCODE -ne 0) { throw "[setup] Mixamo search-index/mirror build failed with exit code $LASTEXITCODE." }
  } else { Write-Host "[setup] Reusing existing Mixamo search index: $MixamoIndex" }
  if (-not (Test-Path -LiteralPath $MixamoIndex -PathType Leaf)) { throw "[setup] Mixamo index build did not produce: $MixamoIndex" }
  $MixamoSizeMB = [Math]::Round((Get-Item -LiteralPath $MixamoIndex).Length / 1MB, 1)
  Write-Host "[setup] Mixamo animation + character index ready: $MixamoIndex ($MixamoSizeMB MB)"
}

function Refresh-InternalCinterCard {
  if (-not $UpdateCinter) { return }
  $Generator = Join-Path $ScriptDir "assets/generate_build_assets.py"
  if (-not (Test-Path -LiteralPath $Generator)) { throw "[setup] generate_build_assets.py not found: $Generator" }
  Write-Host "[setup] Repacking only CONV-CINTER from the freshly forced Cinter RAG."
  Write-Host "[setup] This does not touch Packs, MODs, runtime PlugIns, or consumer downloads."
  $CinterRoot = Split-Path $RepoRoot -Parent
  & $VenvPython $Generator --repo-root $RepoRoot --cinter-root $CinterRoot --skip-examples --skip-dlc-update --skip-rags --skip-mods --skip-packs --only-template CONV-CINTER --force-template CONV-CINTER
  if ($LASTEXITCODE -ne 0) { throw "[setup] CONV-CINTER refresh failed with exit code $LASTEXITCODE" }
  Write-Host "[setup] CONV-CINTER refreshed in Builds\Templates\CONV-CINTER.jpg."
  Write-Host "[setup] A running Debug app will read the replacement card on its next Cinter RAG status/chat request."
}

function Test-AssetInputDirty {
  if (-not $GenerateBuildAssets -or -not $AssetDirtyCheck -or $ForceAssetRefresh) { return }
  $StateTool = Join-Path $ScriptDir "assets/compute_asset_input_state.py"
  if (-not (Test-Path -LiteralPath $StateTool)) { throw "[setup] asset input state tool not found: $StateTool" }
  & $VenvPython $StateTool --repo-root $RepoRoot --output $AssetInputStateFile
  if ($LASTEXITCODE -ne 0) { throw "[setup] failed to compute asset input state." }
  $CurrentState = Get-Content -Raw -LiteralPath $AssetInputStateFile | ConvertFrom-Json
  $AppliedDigest = ""
  if (Test-Path -LiteralPath $AssetAppliedStateFile) {
    $AppliedState = Get-Content -Raw -LiteralPath $AssetAppliedStateFile | ConvertFrom-Json
    $AppliedDigest = [string]$AppliedState.digest
  }
  if (-not $UpdateAssets -and $AppliedDigest -and ([string]$CurrentState.digest -eq $AppliedDigest)) {
    $script:GenerateBuildAssets = $false
    $script:AutoAssetRefresh = $false
    Write-Host "[setup] Registry, DLC, RAG, and template inputs match the last successful asset build; nothing is dirty."
  } else {
    $Selector = Join-Path $ScriptDir "assets/select_dirty_asset_targets.py"
    $Selection = Join-Path $BuildsRoot "Intermediates\Dirty\Assets\dirty_targets.json"
    if (-not (Test-Path -LiteralPath $Selector)) { throw "[setup] asset target selector not found: $Selector" }
    $SelectorArgs = @("--repo-root", $RepoRoot, "--current", $AssetInputStateFile, "--applied", $AssetAppliedStateFile, "--output", $Selection)
    if ($RepackAllAssets) {
      $SelectorArgs += "--force-all"
      Write-Host "[setup] Explicit payload migration: selecting all generated templates, MODs, and Packs."
    }
    & $VenvPython $Selector @SelectorArgs | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "[setup] failed to resolve dirty asset targets." }
    $script:AssetDirtySelectionFile = $Selection
    $Dirty = Get-Content -Raw -LiteralPath $Selection | ConvertFrom-Json
    $DirtyTemplateCount = @($Dirty.dirty_templates).Count
    $DirtyModCount = @($Dirty.selected_mod_stems).Count
    $DirtyPackCount = @($Dirty.selected_pack_stems).Count
    Write-Host "[setup] Dirty asset targets: templates=$DirtyTemplateCount mods=$DirtyModCount packs=$DirtyPackCount."
    if ($DirtyTemplateCount -eq 0 -and $DirtyModCount -eq 0 -and $DirtyPackCount -eq 0) {
      $script:GenerateBuildAssets = $false
      $script:AutoAssetRefresh = $false
      if (-not $UpdateAssets) {
        $AppliedParent = Split-Path -Parent $AssetAppliedStateFile
        New-Item -ItemType Directory -Force -Path $AppliedParent | Out-Null
        Copy-Item -Force -LiteralPath $AssetInputStateFile -Destination $AssetAppliedStateFile
        Write-Host "[setup] No semantic asset targets are dirty; migrated the applied asset state and skipped generation."
      } else {
        Write-Host "[setup] No semantic asset targets are dirty."
      }
    } else {
      Write-Host "[setup] Rebuilding only those templates and their owning MOD/Pack payloads."
    }
  }
}

function Save-AppliedAssetState {
  if (-not $GenerateBuildAssets) { return }
  $StateTool = Join-Path $ScriptDir "assets/compute_asset_input_state.py"
  if (-not (Test-Path -LiteralPath $StateTool)) {
    throw "[setup] asset input state tool not found after generation: $StateTool"
  }
  # Generation can legitimately rewrite watched template/DLC outputs. Record
  # the post-generation state, not the pre-generation snapshot used to decide
  # what was dirty, or the next run will falsely see the generator's own work
  # as new input changes.
  & $VenvPython $StateTool --repo-root $RepoRoot --output $AssetInputStateFile
  if ($LASTEXITCODE -ne 0) { throw "[setup] failed to compute post-generation asset input state." }
  $Parent = Split-Path -Parent $AssetAppliedStateFile
  New-Item -ItemType Directory -Force -Path $Parent | Out-Null
  Copy-Item -Force -LiteralPath $AssetInputStateFile -Destination $AssetAppliedStateFile
  Write-Host "[setup] Recorded successful post-generation asset input state: $AssetAppliedStateFile"
}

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

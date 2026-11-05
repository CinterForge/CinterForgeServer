[CmdletBinding(PositionalBinding=$true)]
param(
  [Parameter(ValueFromRemainingArguments=$true)]
  [string[]] $Args
)

# Build CinterForge (Windows) from the Visual Studio solution (PowerShell 5.1 compatible).
#
# Usage (repo root):
#   .\Cinter build [Debug|Release] [--open]
#
# Solution:
#   CinterForgeDesktop\CinterForge.sln
# Platform:
#   x64 only

$ScriptDir = (Resolve-Path $PSScriptRoot).Path
$ServerDir = (Resolve-Path (Join-Path $ScriptDir "../.." )).Path
$Workspace = (Resolve-Path (Join-Path $ServerDir ".." )).Path
$RepoRoot = Join-Path $Workspace "CinterForgeDesktop"
$WebAppRoot = Join-Path $Workspace "CinterForgeWebApp"
$PluginsRoot = Join-Path $Workspace "CinterForgePlugins"
$BuildsRoot = Join-Path $Workspace "Builds"
$Sln = Join-Path $RepoRoot "CinterForge.sln"
$VenvPython = Join-Path $BuildsRoot "cinterenv\Scripts\python.exe"

$Config = "Debug"
$OpenIde = $false
$GenerateBuildAssets = $false

foreach ($a in $Args) {
  switch ($a) {
    "Debug"   { $Config = "Debug" }
    "debug"   { $Config = "Debug" }
    "Release" { $Config = "Release" }
    "release" { $Config = "Release" }
    "--open"  { $OpenIde = $true }
    "--generate-assets" { Write-Host "[build] WARNING: asset/card generation is app-owned now; ignoring $a. Run the in-app Update DLC Artwork automation instead." }
    "--generate-build-assets" { Write-Host "[build] WARNING: asset/card generation is app-owned now; ignoring $a. Run the in-app Update DLC Artwork automation instead." }
    "--force-assets" { Write-Host "[build] WARNING: asset/card generation is app-owned now; ignoring $a. Run the in-app Update DLC Artwork automation instead." }
  }
}


function Ensure-GenerativeModelsManifest {
  param([string] $Reason)

  $RuntimeManifest = Join-Path $BuildsRoot "Templates\generative_models.json"
  $SourceManifest = Join-Path $WebAppRoot "data\generative_models.json"
  $DlcPipeline = Join-Path $ServerDir "cinter\build_cinterforge\dlc\cinterforge_build_all_dlc.ps1"

  Write-Host "[build] Ensuring app model inventory ($Reason)..."
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $RuntimeManifest) | Out-Null

  if (Test-Path -LiteralPath $SourceManifest) {
    Copy-Item -LiteralPath $SourceManifest -Destination $RuntimeManifest -Force
    Write-Host "[build] Staged model inventory: $SourceManifest -> $RuntimeManifest"
    return
  }

  if (Test-Path -LiteralPath $DlcPipeline) {
    Write-Host "[build] Source model inventory not found; generating via DLC manifest pipeline..."
    & powershell -ExecutionPolicy Bypass -File $DlcPipeline --manifest-only
    if ($LASTEXITCODE -ne 0) { Write-Host "[build] WARNING: DLC/model manifest generation failed with exit code $LASTEXITCODE." }
  } else {
    Write-Host "[build] WARNING: DLC pipeline script not found: $DlcPipeline"
  }

  if (-not (Test-Path -LiteralPath $RuntimeManifest)) {
    throw "[build] missing runtime model inventory after build asset staging: $RuntimeManifest. Run .\Cinter setup or restore CinterForgeWebApp\data\generative_models.json, then rerun build."
  }

  Write-Host "[build] Runtime model inventory ready: $RuntimeManifest"
}


function Get-JavaMajor {
  param([string] $JavaExe)
  try {
    $Output = & $JavaExe -version 2>&1 | Out-String
    if ($Output -match 'version\s+"([0-9]+)') { return [int]$Matches[1] }
  } catch {
    return $null
  }
  return $null
}

function Resolve-MinecraftDatagenJava {
  param([string] $Version)

  $Candidates = @()
  if ($env:JAVA_HOME) { $Candidates += (Join-Path $env:JAVA_HOME "bin\java.exe") }
  $JavaCommand = Get-Command java -ErrorAction SilentlyContinue
  if ($JavaCommand) { $Candidates += $JavaCommand.Source }
  $TemurinRoot = "C:\Program Files\Eclipse Adoptium"
  if (Test-Path -LiteralPath $TemurinRoot) {
    $Candidates += Get-ChildItem -LiteralPath $TemurinRoot -Recurse -Filter java.exe -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName }
  }

  foreach ($Candidate in $Candidates) {
    if (-not $Candidate) { continue }
    if (-not (Test-Path -LiteralPath $Candidate)) { continue }
    $Major = Get-JavaMajor $Candidate
    if ($Major -ge 25) {
      $env:JAVA_HOME = (Resolve-Path (Join-Path (Split-Path -Parent $Candidate) ".." )).Path
      $env:Path = (Split-Path -Parent $Candidate) + ";" + $env:Path
      Write-Host "[build] Java for Minecraft datagen: $env:JAVA_HOME"
      return $Candidate
    }
  }

  throw "[build] Minecraft Java $Version datagen requires Java 25+. Install Temurin 25 or set JAVA_HOME to a Java 25+ JDK, then rerun setup/build."
}


function Test-MinecraftJavaRagInputs {
  param([string] $Version, [string] $RagDir)

  $RequiredFiles = @(
    (Join-Path $RagDir "manifest.json"),
    (Join-Path $RagDir "java_official_$Version.jsonl")
  )

  foreach ($RequiredFile in $RequiredFiles) {
    if (-not (Test-Path -LiteralPath $RequiredFile)) { return $false }
    $Item = Get-Item -LiteralPath $RequiredFile -ErrorAction SilentlyContinue
    if (-not $Item -or $Item.Length -le 0) { return $false }
  }

  return $true
}

function Ensure-MinecraftJavaRagAssets {
  param([string] $Reason)

  $Version = $env:CINTERFORGE_MINECRAFT_JAVA_VERSION
  if (-not $Version) { $Version = "26.2" }
  $RagBuilder = Join-Path $ScriptDir "minecraft\build_minecraft_java_rag.py"
  $RagDir = Join-Path $PluginsRoot "Templates\CONV-CRFT\RAG"
  $ShouldGenerate = ($env:CINTERFORGE_BUILD_GENERATE_MINECRAFT_RAG -eq "1") -or ($env:CINTERFORGE_GENERATE_MINECRAFT_RAG -eq "1") -or ($env:CINTERFORGE_FORCE_MINECRAFT_RAG -eq "1")

  if (-not (Test-Path -LiteralPath $RagBuilder)) {
    Write-Host "[build] WARNING: Minecraft Java RAG builder not found: $RagBuilder"
    return
  }
  if (-not (Test-Path -LiteralPath $RagDir)) {
    Write-Host "[build] WARNING: CraftMaster RAG folder not found; skipping Minecraft Java RAG: $RagDir"
    return
  }

  if (-not $ShouldGenerate) {
    if (Test-MinecraftJavaRagInputs $Version $RagDir) {
      Write-Host "[build] Using checked-in CraftMaster RAG; build will not run Minecraft Java datagen."
      Write-Host "[build] Maintainers can regenerate with CINTERFORGE_BUILD_GENERATE_MINECRAFT_RAG=1."
      return
    }
    Write-Host "[build] WARNING: checked-in CraftMaster RAG for Java $Version is missing or empty in $RagDir."
    Write-Host "[build] WARNING: build will continue, but CraftMaster conversation behavior may be incomplete until setup/regeneration restores it."
    return
  }

  if (-not (Test-Path -LiteralPath $VenvPython)) { throw "Minecraft RAG regeneration requires setup Python: $VenvPython" }
  $null = Resolve-MinecraftDatagenJava $Version
  Write-Host "[build] Regenerating Minecraft Java RAG ($Reason) version=$Version..."
  $OldPythonPath = $env:PYTHONPATH
  try {
    $env:PYTHONPATH = "$ServerDir;$RepoRoot;$OldPythonPath"
    & $VenvPython $RagBuilder --repo-root $RepoRoot --version $Version --write-rag
    if ($LASTEXITCODE -ne 0) { throw "[build] Minecraft Java RAG build failed with exit code $LASTEXITCODE." }
  } finally {
    $env:PYTHONPATH = $OldPythonPath
  }
}

function Verify-MinecraftJavaRagTemplateInputs {
  $Version = $env:CINTERFORGE_MINECRAFT_JAVA_VERSION
  if (-not $Version) { $Version = "26.2" }
  $RagDir = Join-Path $PluginsRoot "Templates\CONV-CRFT\RAG"

  Write-Host "[build] Verifying checked-in CraftMaster RAG inputs: $RagDir"
  if (Test-MinecraftJavaRagInputs $Version $RagDir) {
    Write-Host "[build] CraftMaster RAG inputs ready for Java $Version."
  } else {
    Write-Host "[build] WARNING: checked-in CraftMaster RAG inputs are missing or empty."
  }
}

function Verify-RuntimePluginHydrationInputs {
  $ModelsRoot = Join-Path $BuildsRoot "DLC\Models"
  $PackCards = @()
  if (Test-Path -LiteralPath $ModelsRoot) {
    $PackCards = @(Get-ChildItem -LiteralPath $ModelsRoot -Recurse -File -Filter "*.jpg" -ErrorAction SilentlyContinue | Where-Object { $_.FullName -match "[\\/]Cards[\\/]" })
  }

  if ($PackCards.Count -gt 0) {
    Write-Host "[build] Runtime PlugIns hydration source ready: $($PackCards.Count) Pack payload card(s) under $ModelsRoot"
    Write-Host "[build] Launch will derive DLC\PlugIns\Packs and DLC\PlugIns\Templates from installed DLC\Models Pack payload cards."
  } else {
    Write-Host "[build] WARNING: no Pack payload cards found under Builds\Models\*\Cards."
    Write-Host "[build] WARNING: launch may not hydrate DLC\PlugIns\Templates until setup downloads Pack payload cards or Update DLC Artwork finalizes them."
  }
}

Write-Host "[build] Repo root: $RepoRoot"
Write-Host "[build] Solution: $Sln"
Write-Host "[build] Config: $Config"
Write-Host "[build] Platform: x64"

if (-not (Test-Path -LiteralPath $Sln)) {
  throw "[build] Solution not found: $Sln"
}

if ($OpenIde) {
  Write-Host "[build] Opening solution..."
  Start-Process $Sln
  exit 0
}

Ensure-MinecraftJavaRagAssets "build"

Write-Host "[build] Asset/card generation skipped. Run the app Update DLC Artwork automation to render cards and finalize DLC staging."
Verify-MinecraftJavaRagTemplateInputs
Verify-RuntimePluginHydrationInputs

Ensure-GenerativeModelsManifest "build"

# Locate vswhere
$VsWhere = Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio\Installer\vswhere.exe"
if (-not (Test-Path -LiteralPath $VsWhere)) {
  throw "[build] vswhere not found. Install Visual Studio Community 2026 with C/C++ workloads."
}

$VsInstall = & $VsWhere -latest -products * -requires Microsoft.Component.MSBuild -property installationPath
if (-not $VsInstall) {
  throw "[build] Visual Studio with MSBuild not found."
}

$MSBuild = Join-Path $VsInstall "MSBuild\Current\Bin\MSBuild.exe"
if (-not (Test-Path -LiteralPath $MSBuild)) {
  $MSBuild = Join-Path $VsInstall "MSBuild\17.0\Bin\MSBuild.exe"
}
if (-not (Test-Path -LiteralPath $MSBuild)) {
  throw "[build] MSBuild not found under: $VsInstall"
}

$LogDirectory = Join-Path $BuildsRoot "DerivedData\Logs"
New-Item -ItemType Directory -Force -Path $LogDirectory | Out-Null
$Log = Join-Path $LogDirectory ("build_CinterForge_{0}.log" -f $Config)

Write-Host "[build] MSBuild: $MSBuild"
Write-Host "[build] Log: $Log"
Write-Host "[build] (Configure certs/signing in Visual Studio if required.)"

# IMPORTANT: /flp takes a semicolon-separated sub-argument list. In PowerShell, semicolon is a statement
# separator, so we must pass it as a single argument string.
$FlpArg = ("/flp:logfile={0};verbosity=diagnostic" -f $Log)

& $MSBuild $Sln `
  /m `
  /t:Build `
  /p:Configuration=$Config `
  /p:Platform=x64 `
  /v:minimal `
  /nologo `
  /fl `
  $FlpArg

if ($LASTEXITCODE -ne 0) {
  throw "[build] Build failed with exit code $LASTEXITCODE. See log: $Log"
}

Write-Host ""
Write-Host "[build] Build complete."
Write-Host "[build] Log: $Log"

# Verify the actual Windows staging output before attempting launch.
$IntegrityScript = Join-Path $ScriptDir "orchestration\verify_staged_build.py"
$ProductRoot = Join-Path $BuildsRoot ("win64\{0}" -f $Config)
$IntegrityReport = Join-Path $LogDirectory ("build_integrity_windows_{0}.json" -f $Config)
if (-not (Test-Path -LiteralPath $VenvPython)) { throw "[build integrity] Python missing: $VenvPython" }
& $VenvPython $IntegrityScript --platform windows --configuration $Config --product $ProductRoot --builds-root $BuildsRoot --report $IntegrityReport
$VerifyExitCode = $LASTEXITCODE
$ArchiveScript = Join-Path $ScriptDir "orchestration\archive_build_reports.py"
& $VenvPython $ArchiveScript --platform windows --configuration $Config --builds-root $BuildsRoot
if ($LASTEXITCODE -ne 0) { throw "[build reports] Failed to archive build diagnostics." }
if ($VerifyExitCode -ne 0) { throw "[build integrity] Staged Windows product failed integrity checks: $IntegrityReport" }

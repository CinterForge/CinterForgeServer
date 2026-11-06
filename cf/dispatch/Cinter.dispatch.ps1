# DISPATCHER -- PowerShell command-routing implementation.
# Repo root is passed by the tiny launcher; never derive it from this file's
# location, since this dispatcher can be moved within its owning repository.
# Ownership: public standalone CinterForge commands.
# Preserve argument array, error propagation and existing command semantics.

[CmdletBinding(PositionalBinding=$true)]
param(
  [Parameter(ValueFromRemainingArguments=$true)]
  [string[]] $CommandArgs
)

# Standalone CinterForge command dispatcher (PowerShell 5.1 compatible).
#
# This file lives at the root of the CinterForge repo. It must work whether the
# repo is used as Cinter\CinterForge by internal developers or cloned directly by
# open-source contributors. It intentionally does not perform Cinter product work
# such as registry staging, USD/USDZ Cloudflare sync, or DLC publishing.

$ErrorActionPreference = "Stop"

function Show-Usage {
  Write-Host "Usage: ./Cinter <command> [args...]"
  Write-Host ""
  Write-Host "Commands:"
  Write-Host "  setup"
  Write-Host "  update"
  Write-Host "  build"
  Write-Host "  publish"
  Write-Host "  run"
  Write-Host "  ifplayer cca|zork1|zork2|zork3|dracula|frobozz"
  Write-Host ""
  Write-Host "Notes:"
  Write-Host "  Product registry/USD/Cloudflare work is owned by the parent Cinter wrapper, not"
  Write-Host "  by this standalone CinterForge launcher."
}

if (-not $CommandArgs -or $CommandArgs.Count -lt 1) {
  Show-Usage
  exit 2
}

# Some parent PowerShell wrappers pass the complete command line as one quoted
# argument (for example, "setup --update-dlcs"). Normalize that form here so
# command dispatch and option forwarding remain correct. Correctly separated
# PowerShell arguments are left unchanged.
if ($CommandArgs.Count -eq 1) {
  $JoinedCommandLine = [string]$CommandArgs[0]
  if ($JoinedCommandLine -match "\s") {
    $CommandArgs = @([System.Management.Automation.PSParser]::Tokenize($JoinedCommandLine, [ref]$null) |
      Where-Object { $_.Type -eq "CommandArgument" -or $_.Type -eq "Command" } |
      ForEach-Object { $_.Content })
  }
}

$RepoRoot = (Resolve-Path $env:CINTER_REPO_ROOT).Path
$ServerDir = $RepoRoot
$BuildDir = Join-Path $ServerDir "cf\build_cinterforge"
$CoreFile = Join-Path $ServerDir "CinterCore.py"
$VenvPython = Join-Path (Split-Path -Parent $RepoRoot) "Builds\cinterenv\Scripts\python.exe"

function Get-InteractiveFictionRequiredFiles {
  param(
    [string] $RuntimeRoot,
    [string] $StarterRoot
  )

  $Manifest = Join-Path $RuntimeRoot "manifest.json"
  $ToolPaths = @{ dot = "bin\dot.exe"; neato = "bin\neato.exe" }
  if (Test-Path -LiteralPath $Manifest -PathType Leaf) {
    try {
      $Payload = Get-Content -Raw -LiteralPath $Manifest | ConvertFrom-Json
      foreach ($ToolName in @("dot", "neato")) {
        $Declared = $Payload.tools.$ToolName
        if ($Declared -is [pscustomobject]) { $Declared = [string]$Declared.path }
        else { $Declared = [string]$Declared }
        if ($Declared) { $ToolPaths[$ToolName] = $Declared.Replace("/", "\") }
      }
    } catch { throw "Interactive Fiction runtime manifest is invalid: $Manifest" }
  }
  return @(
    (Join-Path $RuntimeRoot $ToolPaths.dot),
    (Join-Path $RuntimeRoot $ToolPaths.neato),
    $Manifest,
    (Join-Path $StarterRoot "product_manifest.json")
  )
}

$Command = ($CommandArgs[0] | ForEach-Object { $_.ToString() }).ToLowerInvariant()
$Pass = @()
if ($CommandArgs.Count -gt 1) { $Pass = @($CommandArgs[1..($CommandArgs.Count - 1)]) }
$Pass = @($Pass | Where-Object { $_ -ne $null -and $_ -ne "" -and $_ -ne '$null' })

if ($Command -eq "ifplayer") {
  if ($Pass.Count -lt 1) { throw "Usage: ./Cinter ifplayer cca|zork1|zork2|zork3|dracula|frobozz" }
  $Title = ([string]$Pass[0]).ToLowerInvariant()
  if (@("cca", "zork1", "zork2", "zork3", "dracula", "frobozz", "all") -notcontains $Title) {
    throw "Unknown Interactive Fiction title '$Title'. Use cca, zork1, zork2, zork3, dracula, or frobozz. ('all' remains a compatibility alias.)"
  }
  $IfArgs = @()
  if ($Pass.Count -gt 1) { $IfArgs = @($Pass[1..($Pass.Count - 1)]) }
  $Setup = Join-Path $BuildDir "setup_cinterforge.ps1"
  if (-not (Test-Path -LiteralPath $VenvPython -PathType Leaf)) {
    Write-Host "[Cinter ifplayer] Python environment is not staged; running IF-only setup first."
    & powershell -NoProfile -ExecutionPolicy Bypass -File $Setup --if-only
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
  }
  $RuntimeRoot = if ($env:CINTERFORGE_IF_RUNTIME_ROOT) { $env:CINTERFORGE_IF_RUNTIME_ROOT } else { Join-Path (Split-Path -Parent $RepoRoot) "Builds\Tools\InteractiveFiction" }
  $StarterRoot = Join-Path (Split-Path -Parent $RepoRoot) "Builds\InteractiveFiction\Interactive Fiction Starter Pack"
  $Required = @(Get-InteractiveFictionRequiredFiles $RuntimeRoot $StarterRoot)
  if (@($Required | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Leaf) }).Count -gt 0) {
    Write-Host "[Cinter ifplayer] Interactive Fiction product data is not staged; running IF-only setup."
    & powershell -NoProfile -ExecutionPolicy Bypass -File $Setup --if-only
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $Required = @(Get-InteractiveFictionRequiredFiles $RuntimeRoot $StarterRoot)
  }
  foreach ($RequiredFile in $Required) {
    if (-not (Test-Path -LiteralPath $RequiredFile -PathType Leaf)) { throw "Interactive Fiction product is incomplete after setup: $RequiredFile" }
  }
  $env:CINTERFORGE_IF_RUNTIME_ROOT = $RuntimeRoot
  Remove-Item Env:CINTERFORGE_GRAPHVIZ_DOT -ErrorAction SilentlyContinue
  Remove-Item Env:CINTERFORGE_GRAPHVIZ_NEATO -ErrorAction SilentlyContinue
  Remove-Item Env:CINTERFORGE_ZMACHINE_TESTER -ErrorAction SilentlyContinue
  $OldPythonPath = $env:PYTHONPATH
  try {
    $env:PYTHONPATH = "$ServerDir;$OldPythonPath"
    Push-Location $RepoRoot
    try { & $VenvPython -m cf.ifplayer.Server.engine.ifplayer $Title @IfArgs; exit $LASTEXITCODE } finally { Pop-Location }
  } finally { $env:PYTHONPATH = $OldPythonPath }
}

if ($Command -eq "run") {
  if (-not (Test-Path -LiteralPath $CoreFile)) {
    throw "CinterCore.py not found: $CoreFile"
  }
  if (Test-Path -LiteralPath $VenvPython) {
    & $VenvPython $CoreFile @($Pass)
    exit $LASTEXITCODE
  }
  $Python = Get-Command python -ErrorAction SilentlyContinue
  if (-not $Python) { throw "python not found and venv python missing: $VenvPython" }
  & python $CoreFile @($Pass)
  exit $LASTEXITCODE
}

$Target = $null
switch ($Command) {
  "setup"   { $Target = Join-Path $BuildDir "setup_cinterforge.ps1" }
  "update"  { $Target = Join-Path $BuildDir "update_cinterforge.ps1" }
  "build"   { $Target = Join-Path $BuildDir "build_cinterforge.ps1" }
  "publish" { $Target = Join-Path $BuildDir "publish_cinterforge.ps1" }
  "help"    { Show-Usage; exit 0 }
  "-h"      { Show-Usage; exit 0 }
  "--help"  { Show-Usage; exit 0 }
  default {
    Write-Host "Unknown command: $Command"
    Show-Usage
    exit 2
  }
}

if (-not (Test-Path -LiteralPath $Target)) {
  throw "Command script not found: $Target"
}

powershell -NoProfile -ExecutionPolicy Bypass -File $Target @($Pass)
exit $LASTEXITCODE

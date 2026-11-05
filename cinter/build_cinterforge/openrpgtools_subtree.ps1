param(
  [ValidateSet("status", "pull", "split")][string]$Action = "status",
  [string]$Branch = "openrpgtools-contribution"
)
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..\..\..")).Path
$Prefix = "ThirdParty/OpenRPGTools/3D-Action-RPG-JavaScript"
$Remote = "openrpgtools"
$Url = if ($env:CINTERFORGE_OPENRPGTOOLS_URL) { $env:CINTERFORGE_OPENRPGTOOLS_URL } else { "https://github.com/hdevx/3D-Action-RPG-JavaScript.git" }
$UpstreamBranch = if ($env:CINTERFORGE_OPENRPGTOOLS_BRANCH) { $env:CINTERFORGE_OPENRPGTOOLS_BRANCH } else { "main" }

$ExistingUrl = (& git -C $RepoRoot remote get-url $Remote 2>$null)
if ($LASTEXITCODE -ne 0 -or -not $ExistingUrl) { & git -C $RepoRoot remote add $Remote $Url }
elseif ($ExistingUrl.Trim() -ne $Url) { & git -C $RepoRoot remote set-url $Remote $Url }
if ($LASTEXITCODE -ne 0) { throw "Failed to configure OpenRPGTools remote." }

switch ($Action) {
  "status" {
    & git -C $RepoRoot status --short -- $Prefix
    & git -C $RepoRoot log -1 --oneline -- $Prefix
  }
  "pull" {
    & git -C $RepoRoot fetch $Remote $UpstreamBranch
    if ($LASTEXITCODE -ne 0) { throw "Failed to fetch OpenRPGTools." }
    & git -C $RepoRoot subtree pull "--prefix=$Prefix" $Remote $UpstreamBranch --squash -m "Update OpenRPGTools 3D Action RPG subtree"
    if ($LASTEXITCODE -ne 0) { throw "Failed to pull OpenRPGTools subtree." }
  }
  "split" {
    & git -C $RepoRoot branch -D $Branch 2>$null | Out-Null
    & git -C $RepoRoot subtree split "--prefix=$Prefix" -b $Branch
    if ($LASTEXITCODE -ne 0) { throw "Failed to split OpenRPGTools contribution branch." }
    Write-Host "[openrpgtools] Contribution branch ready: $Branch"
  }
}

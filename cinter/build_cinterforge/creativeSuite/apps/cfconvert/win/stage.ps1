# Native Windows stage adapter for cinterforge-converter.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../../../env/windows.ps1')
Invoke-SuiteStage 'cinterforge-converter'

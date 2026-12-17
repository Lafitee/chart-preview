$ErrorActionPreference = 'Stop'
$buildScript = Join-Path $PSScriptRoot '铺面预览软件\工作文件\Build.ps1'
& $buildScript
if ($LASTEXITCODE -ne 0) { throw '软件构建失败。' }
Write-Output '构建完成：铺面预览软件\工作文件\KSM to SDVX.exe'

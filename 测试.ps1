$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot '铺面预览软件\工作文件\单文件验证\Run.ps1')
if ($LASTEXITCODE -ne 0) { throw '验证失败。' }

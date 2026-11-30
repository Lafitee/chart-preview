$ErrorActionPreference = 'Stop'
$appDirectory = Join-Path $PSScriptRoot '铺面预览软件\工作文件'
& (Join-Path $appDirectory '替换转铺验证\Run.ps1')
if ($LASTEXITCODE -ne 0) { throw '替换转铺验证失败。' }
foreach ($testFile in @('编号设置验证\VerifyIds.py','同曲合并验证\VerifyMerge.py')) {
    python.exe -X utf8 -B (Join-Path $appDirectory $testFile)
    if ($LASTEXITCODE -ne 0) { throw ('验证失败：' + $testFile) }
}
Write-Output '测试完成。测试自行生成短音频和铺面，不需要原版游戏文件或歌曲包。'

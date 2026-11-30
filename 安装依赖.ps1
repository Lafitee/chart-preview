$ErrorActionPreference = 'Stop'
$packageRoot = $PSScriptRoot
$pythonCommand = Get-Command python.exe -ErrorAction Stop
& $pythonCommand.Source -c "import sys, struct; assert sys.version_info[:2] == (3,14) and struct.calcsize('P') == 8, 'Please install Python 3.14 x64 and enable Add Python to PATH'"
if ($LASTEXITCODE -ne 0) { throw '请先安装 Python 3.14 x64，并启用 Add Python to PATH。' }
$dependencyDirectory = Join-Path $packageRoot 'tools\vendor'
& $pythonCommand.Source -m pip install --upgrade --only-binary=:all: --target $dependencyDirectory -r (Join-Path $packageRoot 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw '依赖安装失败，请检查网络和 Python 版本后重试。' }
Write-Output '依赖已安装到本项目 tools\vendor，不包含任何歌曲。'

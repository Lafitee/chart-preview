param([string]$OutputPath)
$ErrorActionPreference = 'Stop'
& python.exe -X utf8 -B (Join-Path $PSScriptRoot 'PrepareDotnet.py')
if ($LASTEXITCODE -ne 0) { throw 'Microsoft SDK preparation failed' }
& python.exe -X utf8 -B (Join-Path $PSScriptRoot 'PrepareRuntime.py')
if ($LASTEXITCODE -ne 0) { throw 'Private Python runtime preparation failed' }
$sdk = Join-Path $PSScriptRoot '单文件构建\dotnet-sdk-10.0.404\dotnet.exe'
$publishDirectory = Join-Path $PSScriptRoot '单文件构建\publish'
$env:DOTNET_CLI_HOME = Join-Path $PSScriptRoot '单文件构建\dotnet-home'
$env:NUGET_PACKAGES = Join-Path $PSScriptRoot '单文件构建\nuget-packages'
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:DOTNET_NOLOGO = '1'
$env:DOTNET_SKIP_FIRST_TIME_EXPERIENCE = '1'
$env:DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE = 'true'
& $sdk publish (Join-Path $PSScriptRoot 'ChartPreview.Standalone.csproj') -c Release -r win-x64 --self-contained true -o $publishDirectory --nologo
if ($LASTEXITCODE -ne 0) { throw 'Self-contained executable build failed' }
$destination = if ($OutputPath) { [System.IO.Path]::GetFullPath($OutputPath) } else { Join-Path $PSScriptRoot 'KSM to SDVX.exe' }
Copy-Item -LiteralPath (Join-Path $publishDirectory 'KSM to SDVX.exe') -Destination $destination -Force
Write-Output $destination

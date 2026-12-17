$ErrorActionPreference = 'Stop'
$work = Split-Path -Parent $PSScriptRoot
& (Join-Path $work 'Build.ps1') -FrameworkBuild -OutputPath (Join-Path $PSScriptRoot 'KSM to SDVX.exe')
$framework = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$references = @('System.Web.Extensions.dll','System.Xaml.dll','WPF\WindowsBase.dll','WPF\PresentationCore.dll','WPF\PresentationFramework.dll') |
    ForEach-Object { '/reference:' + (Join-Path $framework $_) }
& (Join-Path $framework 'csc.exe') /nologo /target:exe /codepage:65001 ('/out:'+(Join-Path $PSScriptRoot 'VerifyCategorySelection.exe')) $references (Join-Path $PSScriptRoot 'VerifyCategorySelection.cs')
if ($LASTEXITCODE -ne 0) { throw 'Category selection verification compilation failed' }
& (Join-Path $PSScriptRoot 'VerifyCategorySelection.exe')
if ($LASTEXITCODE -ne 0) { throw 'Category selection verification failed' }

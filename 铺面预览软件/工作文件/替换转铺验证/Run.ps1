$ErrorActionPreference = 'Stop'
$work = Split-Path -Parent $PSScriptRoot
& (Join-Path $work 'Build.ps1') -FrameworkBuild -OutputPath (Join-Path $PSScriptRoot 'KSM to SDVX.exe')
if ($LASTEXITCODE -ne 0) { throw 'Application build failed' }
$framework = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$references = @('System.Web.Extensions.dll','System.Xaml.dll','WPF\WindowsBase.dll','WPF\PresentationCore.dll','WPF\PresentationFramework.dll') |
    ForEach-Object { '/reference:' + (Join-Path $framework $_) }
& (Join-Path $framework 'csc.exe') /nologo /target:exe /codepage:65001 ('/out:'+(Join-Path $PSScriptRoot 'VerifyReplacementUI.exe')) $references (Join-Path $PSScriptRoot 'VerifyReplacementUI.cs')
if ($LASTEXITCODE -ne 0) { throw 'Replacement UI verification compilation failed' }
& (Join-Path $PSScriptRoot 'VerifyReplacementUI.exe')
if ($LASTEXITCODE -ne 0) { throw 'Replacement UI verification failed' }
python -X utf8 -B (Join-Path $PSScriptRoot 'VerifyReplacement.py')
if ($LASTEXITCODE -ne 0) { throw 'Replacement export verification failed' }

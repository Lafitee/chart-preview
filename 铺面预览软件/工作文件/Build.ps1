param([string]$OutputPath, [switch]$FrameworkBuild)

$ErrorActionPreference = 'Stop'
if (-not $FrameworkBuild) {
    & (Join-Path $PSScriptRoot 'BuildStandalone.ps1') -OutputPath $OutputPath
    if ($LASTEXITCODE -ne 0) { throw 'Standalone build failed' }
    return
}
$framework = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$wpf = Join-Path $framework 'WPF'
$compiler = Join-Path $framework 'csc.exe'

$references = @(
    (Join-Path $framework 'System.Web.Extensions.dll')
    (Join-Path $framework 'System.Windows.Forms.dll')
    (Join-Path $framework 'System.IO.Compression.dll')
    (Join-Path $wpf 'WindowsBase.dll')
    (Join-Path $wpf 'PresentationCore.dll')
    (Join-Path $wpf 'PresentationFramework.dll')
    (Join-Path $framework 'System.Xaml.dll')
) | ForEach-Object { '/reference:' + $_ }

$output = if ($OutputPath) { [System.IO.Path]::GetFullPath($OutputPath) } else { Join-Path $PSScriptRoot 'KSM to SDVX.exe' }
$bundle = Join-Path $PSScriptRoot '..\..\tools\reference\romaji-component.zip'
& python.exe -X utf8 -B (Join-Path $PSScriptRoot 'PrepareRuntime.py')
if ($LASTEXITCODE -ne 0) { throw 'Private runtime preparation failed' }
$runtimeBundle = Join-Path $PSScriptRoot '内置运行构建\runtime.zip'
$runtimeManifest = Join-Path $PSScriptRoot '内置运行构建\runtime-manifest.json'
$buildDirectory = Join-Path $PSScriptRoot ('.build-' + [Guid]::NewGuid().ToString('N'))
$staged = Join-Path $buildDirectory (Split-Path -Leaf $output)
$source = 'Program.cs', 'Kson.cs', 'AudioGrouping.cs', 'KshReader.cs', 'VoxReader.cs', 'LibraryPaths.cs', 'LibraryManagement.cs', 'CameraSettings.cs', 'SongNumberSettings.cs', 'ChartView.cs', 'SongExport.cs', 'RunLog.cs', 'BundledRuntime.cs' | ForEach-Object { Join-Path $PSScriptRoot $_ }
$resource = '/resource:' + (Join-Path $PSScriptRoot 'MainWindow.xaml') + ',MainWindow.xaml'
$icon = Join-Path $PSScriptRoot 'AppIcon.ico'

try {
    [void][System.IO.Directory]::CreateDirectory($buildDirectory)
    & $compiler /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 ("/out:" + $staged) ("/win32icon:" + $icon) $resource ("/resource:" + $icon + ",AppIcon.ico") ("/resource:" + $runtimeBundle + ",ChartPreview.Runtime.zip") ("/resource:" + $runtimeManifest + ",ChartPreview.RuntimeManifest.json") $references $source
    if ($LASTEXITCODE -ne 0) { throw 'Build failed' }

    # Windows loads the PE normally. Python reads the appended ZIP from the same executable.
    $inputStream = [System.IO.File]::OpenRead($bundle)
    try {
        $outputStream = [System.IO.File]::Open($staged, [System.IO.FileMode]::Append)
        try { $inputStream.CopyTo($outputStream) }
        finally { $outputStream.Dispose() }
    }
    finally { $inputStream.Dispose() }

    Move-Item -LiteralPath $staged -Destination $output -Force
}
finally {
    if (Test-Path -LiteralPath $staged) { Remove-Item -LiteralPath $staged }
    if (Test-Path -LiteralPath $buildDirectory) { Remove-Item -LiteralPath $buildDirectory }
}
Write-Output $output

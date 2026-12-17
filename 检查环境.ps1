$ErrorActionPreference = 'Stop'
$executable = Join-Path $PSScriptRoot '铺面预览软件\工作文件\KSM to SDVX.exe'
if (!(Test-Path -LiteralPath $executable)) { throw '请先构建软件。' }
$info = New-Object System.Diagnostics.ProcessStartInfo
$info.FileName = $executable
$info.Arguments = '--runtime-check'
$info.UseShellExecute = $false
$info.CreateNoWindow = $true
$info.RedirectStandardInput = $true
$info.RedirectStandardOutput = $true
$info.RedirectStandardError = $true
$info.StandardOutputEncoding = [System.Text.Encoding]::UTF8
$info.StandardErrorEncoding = [System.Text.Encoding]::UTF8
$process = New-Object System.Diagnostics.Process
$process.StartInfo = $info
[void]$process.Start()
$process.StandardInput.Close()
$outputTask = $process.StandardOutput.ReadToEndAsync()
$errorTask = $process.StandardError.ReadToEndAsync()
$process.WaitForExit()
$outputText = $outputTask.GetAwaiter().GetResult()
$errorText = $errorTask.GetAwaiter().GetResult()
if ($process.ExitCode -ne 0) { throw ('内置组件检查失败：' + $errorText + $outputText) }
$report = $outputText | ConvertFrom-Json
if (!$report.passed) { throw '内置组件未通过检查。' }
Write-Output $outputText
Write-Output '内置环境检查通过，无需系统 Python 或 .NET。'

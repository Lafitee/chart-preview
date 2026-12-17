$ErrorActionPreference = 'Stop'
$workRoot = Split-Path -Parent $PSScriptRoot
& (Join-Path $workRoot 'Build.ps1') -OutputPath (Join-Path $PSScriptRoot 'KSM to SDVX.exe')
if ($LASTEXITCODE -ne 0) { throw 'Single executable build failed' }
python.exe -X utf8 -B (Join-Path $PSScriptRoot 'VerifySingleFile.py')
if ($LASTEXITCODE -ne 0) { throw 'Isolated single-executable verification failed' }
$sdk = Join-Path $workRoot '单文件构建\dotnet-sdk-10.0.404\dotnet.exe'
$env:DOTNET_CLI_HOME = Join-Path $workRoot '单文件构建\dotnet-home'
$env:NUGET_PACKAGES = Join-Path $workRoot '单文件构建\nuget-packages'
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:DOTNET_ROOT = Split-Path -Parent $sdk
$env:DOTNET_ROOT_X64 = $env:DOTNET_ROOT
$env:CHART_PREVIEW_CACHE_ROOT = Join-Path $PSScriptRoot '组件缓存'
& $sdk build (Join-Path $PSScriptRoot 'VerifyBridge.Modern.csproj') -c Release --nologo --ignore-failed-sources
if ($LASTEXITCODE -ne 0) { throw 'Bridge verifier build failed' }
$modernTest = Join-Path $PSScriptRoot '现代桥接\net10.0-windows'
$fixture = Join-Path $modernTest ('Fixture-' + [Guid]::NewGuid().ToString('N'))
[void][System.IO.Directory]::CreateDirectory($fixture)
$fixtureCode = @'
from pathlib import Path
import json, math, shutil, struct, sys, wave
root=Path(sys.argv[1]); a=root/'nov'; b=root/'exh'; a.mkdir(); b.mkdir()
settings=root/'legacy-settings'; settings.mkdir()
samples={
 '转铺设置.json':{'Version':2,'RebuildAutoTilt':True,'AutoTiltGain':.6,'ManualTiltGain':.6,'PitchGain':.25,'ZoomGain':.25,'AutoSmoothingMs':100,'ScrollEffects':True,'SideGain':1,'SplitGain':1,'RotationGain':1,'LimitPitchZoom':True},
 '编号设置.json':{'Version':1,'Automatic':False,'StartId':2400,'ManualReservedText':'1000-1009'},
 '歌曲扫描路径.json':{'Version':1,'Paths':[{'Path':str(a),'Kind':'ksm','Enabled':True},{'Path':str(root/'example-mod'),'Kind':'mod','Enabled':False}]}
}
for name,value in samples.items(): (settings/name).write_text(json.dumps(value,ensure_ascii=False),'utf-8')
with wave.open(str(a/'main.wav'),'wb') as f:
 f.setparams((2,2,44100,0,'NONE','not compressed'))
 f.writeframes(b''.join(struct.pack('<hh',int(5000*math.sin(i*2*math.pi*330/44100)),int(5000*math.sin(i*2*math.pi*330/44100))) for i in range(44100*3)))
shutil.copy2(a/'main.wav',b/'main.wav')
d={'format_version':1,'meta':{'title':'Bridge Song','artist':'Test','difficulty':0,'level':7},'audio':{'bgm':{'filename':'main.wav'}},'beat':{'bpm':[[0,150]],'time_sig':[[0,[4,4]]]},'note':{'bt':[[240],[],[],[]],'fx':[[],[]],'laser':[[],[]]}}
(a/'nov.kson').write_text(json.dumps(d),'utf-8')
(b/'exh.ksh').write_text('title=Bridge Song\nartist=Test\ndifficulty=extended\nlevel=18.7\nt=150\nm=main.wav\n--\n0000|00|--\n1000|00|--\n--\n','utf-8')
'@
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$fixtureCode | python.exe -X utf8 -B - $fixture
if ($LASTEXITCODE -ne 0) { throw 'Bridge fixture creation failed' }
$originalPath = $env:PATH
$originalHome = $env:PYTHONHOME
$originalPythonPath = $env:PYTHONPATH
try {
    $env:PATH = $env:WINDIR + '\System32;' + $env:WINDIR
    $env:PYTHONHOME = Join-Path $PSScriptRoot 'invalid-python'
    $env:PYTHONPATH = Join-Path $PSScriptRoot 'invalid-package'
    & (Join-Path $modernTest 'VerifyBridge.exe') $fixture (Join-Path $fixture 'legacy-settings')
    if ($LASTEXITCODE -ne 0) { throw 'Bridge/scanner/WPF verification failed' }
}
finally { $env:PATH = $originalPath; $env:PYTHONHOME = $originalHome; $env:PYTHONPATH = $originalPythonPath }
foreach ($entryPoint in @('VerifyCategorySelection','VerifyReplacementUI')) {
    & $sdk build (Join-Path $PSScriptRoot 'VerifyUI.Modern.csproj') -c Release --nologo --ignore-failed-sources ('-p:StartupObject=' + $entryPoint)
    if ($LASTEXITCODE -ne 0) { throw ('UI verifier build failed: ' + $entryPoint) }
    & (Join-Path $PSScriptRoot '现代界面\net10.0-windows\VerifyUI.exe')
    if ($LASTEXITCODE -ne 0) { throw ('UI verification failed: ' + $entryPoint) }
}
Write-Output 'Self-contained runtime, conversion, management, scanners and UI checks passed.'

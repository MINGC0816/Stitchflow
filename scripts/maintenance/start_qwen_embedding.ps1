$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$pythonPath = Join-Path $projectRoot 'deps\qwen-embedding-env\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw '请先按docs/video_match_v2/stage03_contract.md安装独立依赖环境。' }
$health = $null
try { $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8791/health' -TimeoutSec 2 } catch { }
if ($health) {
    if ($health.model -eq 'Qwen3-Embedding-0.6B') { Write-Output 'Qwen Embedding已在运行。'; exit 0 }
    throw '8791端口已被其他服务使用。'
}
$logRoot = Join-Path $projectRoot 'data\video_match_v2\local-embedding'
New-Item -ItemType Directory -Force -Path $logRoot | Out-Null
$previousPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = ''
try {
    $process = Start-Process -FilePath $pythonPath -ArgumentList '-m scripts.maintenance.qwen_embedding_server' -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logRoot 'server.stdout.log') -RedirectStandardError (Join-Path $logRoot 'server.stderr.log') -PassThru
} finally { $env:PYTHONPATH = $previousPythonPath }
$process.Id | Set-Content -LiteralPath (Join-Path $logRoot 'server.pid')
Write-Output ('已启动Qwen Embedding进程：' + $process.Id)

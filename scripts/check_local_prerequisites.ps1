param(
    [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
)

$ErrorActionPreference = "Continue"
$failed = $false

function Write-Check {
    param(
        [string]$Name,
        [bool]$Passed,
        [string]$Detail,
        [bool]$Required = $true
    )

    if ($Passed) {
        Write-Host "[通过] $Name - $Detail" -ForegroundColor Green
        return
    }

    if ($Required) {
        Write-Host "[缺少] $Name - $Detail" -ForegroundColor Red
        $script:failed = $true
        return
    }

    Write-Host "[可选] $Name - $Detail" -ForegroundColor Yellow
}

function Test-Endpoint {
    param([string]$Name, [string]$Uri)

    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri $Uri -TimeoutSec 3
        Write-Check $Name ($response.StatusCode -ge 200 -and $response.StatusCode -lt 300) "$Uri（HTTP $($response.StatusCode)）" $false
    } catch {
        Write-Check $Name $false "$Uri 当前不可达；服务未启动时这是正常状态。" $false
    }
}

function Test-ListeningPort {
    param([int]$Port)

    $listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($listener) {
        Write-Check "端口 $Port" $false "已有进程监听；启动 CinePilot 时需确认这是否是已有实例。" $false
    } else {
        Write-Check "端口 $Port" $true "空闲。" $false
    }
}

Write-Host "CinePilot 本地环境检查" -ForegroundColor Cyan
Write-Host "项目目录：$ProjectRoot"
Write-Host ""

$pythonLauncher = Get-Command py -ErrorAction SilentlyContinue
$python312Found = $false
$pythonDetail = "请安装 Python 3.12+，并重新运行本检查。"
if ($pythonLauncher) {
    $pythonOutput = & $pythonLauncher.Source -3 --version 2>&1
    if ($LASTEXITCODE -eq 0) {
        $python312Found = $true
        $pythonDetail = ($pythonOutput | Out-String).Trim()
    }
}
if (-not $python312Found) {
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if ($pythonCommand) {
        $pythonOutput = & $pythonCommand.Source --version 2>&1
        $pythonText = ($pythonOutput | Out-String).Trim()
        if ($pythonText -match "Python\s+(\d+)\.(\d+)") {
            $python312Found = ([int]$Matches[1] -gt 3) -or (([int]$Matches[1] -eq 3) -and ([int]$Matches[2] -ge 12))
            $pythonDetail = $pythonText
        }
    }
}
Write-Check "Python 3.12+" $python312Found $pythonDetail

$nodeCommand = Get-Command node -ErrorAction SilentlyContinue
$nodeFound = $false
$nodeDetail = "请安装 Node.js 20+。"
if ($nodeCommand) {
    $nodeText = (& $nodeCommand.Source --version 2>&1 | Out-String).Trim()
    if ($nodeText -match "v?(\d+)\.") {
        $nodeFound = [int]$Matches[1] -ge 20
        $nodeDetail = $nodeText
    }
}
Write-Check "Node.js 20+" $nodeFound $nodeDetail

$npmCommand = Get-Command npm -ErrorAction SilentlyContinue
Write-Check "npm" ($null -ne $npmCommand) $(if ($npmCommand) { $npmCommand.Source } else { "请重新安装 Node.js 或修复 PATH。" })

$ffmpegCommand = Get-Command ffmpeg -ErrorAction SilentlyContinue
Write-Check "FFmpeg" ($null -ne $ffmpegCommand) $(if ($ffmpegCommand) { $ffmpegCommand.Source } else { "MV 合成和视频抽帧需要 FFmpeg，并将其加入 PATH。" })

$backendPython = Join-Path $ProjectRoot "backend\.venv\Scripts\python.exe"
$backendReady = Test-Path -LiteralPath $backendPython
Write-Check "后端虚拟环境" $backendReady $(if ($backendReady) { $backendPython } else { "尚未创建；按 README 的快速开始步骤创建并安装后端依赖。" })
if ($backendReady) {
    & $backendPython -c "import alembic, fastapi, sqlalchemy" 2>$null
    $backendPackagesReady = $LASTEXITCODE -eq 0
    Write-Check "后端核心依赖" $backendPackagesReady $(if ($backendPackagesReady) { "FastAPI、SQLAlchemy 和 Alembic 可导入。" } else { "依赖不完整；在 backend 目录运行 .\.venv\Scripts\python.exe -m pip install -r requirements.txt。" })
}

$frontendModules = Join-Path $ProjectRoot "frontend\node_modules"
$viteCommand = Join-Path $frontendModules ".bin\vite.cmd"
$frontendReady = Test-Path -LiteralPath $viteCommand
Write-Check "前端依赖" $frontendReady $(if ($frontendReady) { "Vite 启动命令已安装。" } else { "尚未安装或不完整；在 frontend 目录运行 npm install。" })

$nvidiaCommand = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if ($nvidiaCommand) {
    $gpuText = (& $nvidiaCommand.Source --query-gpu=name,memory.total --format=csv,noheader 2>&1 | Out-String).Trim()
    Write-Check "NVIDIA GPU（仅本地视频生成需要）" ($LASTEXITCODE -eq 0) $gpuText $false
} else {
    Write-Check "NVIDIA GPU（仅本地视频生成需要）" $false "未找到 nvidia-smi；分镜、编辑与导出提示词仍可使用。" $false
}

Test-ListeningPort 8000
Test-ListeningPort 5173
Test-Endpoint "CinePilot API（可选运行状态）" "http://127.0.0.1:8000/api/v1/health"
Test-Endpoint "本地 ComfyUI（可选）" "http://127.0.0.1:8188/system_stats"
Test-Endpoint "本地 tela（可选）" "http://127.0.0.1:8765/health"

Write-Host ""
if ($failed) {
    Write-Host "检查未通过：先处理上面的必需项，再运行 scripts/start_cinepilot.bat。" -ForegroundColor Red
    exit 1
}

Write-Host "必需环境已具备，可以运行 scripts/start_cinepilot.bat。" -ForegroundColor Green
exit 0

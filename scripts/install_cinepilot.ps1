param(
    [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
)

$ErrorActionPreference = "Stop"

function Invoke-CheckedCommand {
    param(
        [string]$Executable,
        [string[]]$Arguments,
        [string]$WorkingDirectory
    )

    Push-Location -LiteralPath $WorkingDirectory
    try {
        & $Executable @Arguments
        if ($LASTEXITCODE -ne 0) {
            throw "命令失败（退出码 $LASTEXITCODE）：$Executable $($Arguments -join ' ')"
        }
    } finally {
        Pop-Location
    }
}

$pythonLauncher = Get-Command py -ErrorAction SilentlyContinue
if (-not $pythonLauncher) {
    throw "未找到 Python Launcher。请安装 Python 3.12+，并勾选 Python Launcher。"
}
$pythonVersion = (& $pythonLauncher.Source -3 --version 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $pythonVersion -notmatch "Python\s+(\d+)\.(\d+)") {
    throw "无法通过 Python Launcher 检测 Python 3.12+。当前检查结果：$pythonVersion"
}
$pythonMajor = [int]$Matches[1]
$pythonMinor = [int]$Matches[2]
if (($pythonMajor -lt 3) -or ($pythonMajor -eq 3 -and $pythonMinor -lt 12)) {
    throw "需要 Python 3.12 或更高版本。当前版本：$pythonVersion"
}

$nodeCommand = Get-Command node -ErrorAction SilentlyContinue
$npmCommand = Get-Command npm -ErrorAction SilentlyContinue
if (-not $nodeCommand -or -not $npmCommand) {
    throw "未找到 Node.js 或 npm。构建本地界面需要 Node.js 20+。"
}
$nodeVersion = (& $nodeCommand.Source --version 2>&1 | Out-String).Trim()
if ($nodeVersion -notmatch "v?(\d+)\." -or [int]$Matches[1] -lt 20) {
    throw "需要 Node.js 20 或更高版本。当前版本：$nodeVersion"
}

$backendDirectory = Join-Path $ProjectRoot "backend"
$frontendDirectory = Join-Path $ProjectRoot "frontend"
$backendPython = Join-Path $backendDirectory ".venv\Scripts\python.exe"

Write-Host "准备 CinePilot 本地运行环境" -ForegroundColor Cyan
Write-Host "项目目录：$ProjectRoot"

if (-not (Test-Path -LiteralPath $backendPython)) {
    Write-Host "创建后端 Python 虚拟环境..."
    Invoke-CheckedCommand -Executable $pythonLauncher.Source -Arguments @("-3", "-m", "venv", ".venv") -WorkingDirectory $backendDirectory
}

Write-Host "安装或更新后端依赖..."
Invoke-CheckedCommand -Executable $backendPython -Arguments @("-m", "pip", "install", "-r", "requirements.txt") -WorkingDirectory $backendDirectory

if (Test-Path -LiteralPath (Join-Path $frontendDirectory "package-lock.json")) {
    Write-Host "按锁定版本安装前端依赖..."
    Invoke-CheckedCommand -Executable $npmCommand.Source -Arguments @("ci") -WorkingDirectory $frontendDirectory
} else {
    Write-Host "安装前端依赖..."
    Invoke-CheckedCommand -Executable $npmCommand.Source -Arguments @("install") -WorkingDirectory $frontendDirectory
}

Write-Host "构建单机界面..."
Invoke-CheckedCommand -Executable $npmCommand.Source -Arguments @("run", "build") -WorkingDirectory $frontendDirectory

Write-Host "升级本地数据库结构..."
Invoke-CheckedCommand -Executable $backendPython -Arguments @("-m", "alembic", "upgrade", "head") -WorkingDirectory $backendDirectory

$ffmpegCommand = Get-Command ffmpeg -ErrorAction SilentlyContinue
if (-not $ffmpegCommand) {
    Write-Warning "未找到 FFmpeg。分镜和提示词功能可用；MV 合成与视频抽帧需安装 FFmpeg 并加入 PATH。"
}

Write-Host ""
Write-Host "安装准备完成。双击 scripts\start_cinepilot.bat 启动 CinePilot。" -ForegroundColor Green
Write-Host "用户数据仍位于项目 backend 目录；卸载或升级前请先按 README 备份数据库和 data 文件夹。"

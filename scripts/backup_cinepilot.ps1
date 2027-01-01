param(
    [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path,
    [string]$BackupRoot = ""
)

$ErrorActionPreference = "Stop"
$backendDirectory = Join-Path $ProjectRoot "backend"
$python = Join-Path $backendDirectory ".venv\Scripts\python.exe"
$liveDatabase = Join-Path $backendDirectory "cinepilot.db"
if (-not $BackupRoot) {
    $BackupRoot = Join-Path $ProjectRoot "backups"
}

if (-not (Test-Path -LiteralPath $python)) {
    throw "CinePilot 后端环境不存在：$python。请先运行 scripts\install_cinepilot.ps1。"
}
if (-not (Test-Path -LiteralPath $liveDatabase)) {
    throw "未找到本地数据库：$liveDatabase。确认 CinePilot 已至少启动过一次。"
}

$stamp = Get-Date -Format "yyyyMMdd-HHmmss-fff"
$snapshot = Join-Path $BackupRoot "CinePilot-local-$stamp"
$databaseDirectory = Join-Path $snapshot "database"
New-Item -ItemType Directory -Path $databaseDirectory -Force | Out-Null

Push-Location -LiteralPath $backendDirectory
try {
    & $python "scripts\db_backup.py" backup --db "cinepilot.db" --dir $databaseDirectory
    if ($LASTEXITCODE -ne 0) {
        throw "SQLite 在线备份失败，退出码：$LASTEXITCODE"
    }
} finally {
    Pop-Location
}

$dataDirectory = Join-Path $backendDirectory "data"
if (Test-Path -LiteralPath $dataDirectory) {
    Copy-Item -LiteralPath $dataDirectory -Destination (Join-Path $snapshot "data") -Recurse
} else {
    New-Item -ItemType Directory -Path (Join-Path $snapshot "data") | Out-Null
}

$manifest = @(
    "CinePilot 本地数据快照",
    "创建时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')",
    "数据库：database 目录中的 SQLite 在线备份（已自动执行完整性校验）",
    "本地文件：data 目录的副本；可能包含项目配置、参考图、生成输出和本地服务凭据。",
    "恢复前先关闭 CinePilot，并阅读 README 的数据库恢复说明。",
    "此快照没有加密。请保存在受控的本地磁盘，不要上传或分享。"
)
Set-Content -LiteralPath (Join-Path $snapshot "README.txt") -Value $manifest -Encoding UTF8

Write-Host "本地快照已创建：$snapshot" -ForegroundColor Green
Write-Host "快照可能包含 API Key 或本地服务凭据；请限制该目录的访问权限，不要上传或分享。"

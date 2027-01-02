param(
    [int]$Port = 8000,
    [switch]$Yes
)

$ErrorActionPreference = 'Stop'
$base = "http://127.0.0.1:$Port/api/v1"
$headers = @{ 'X-CinePilot-Control' = 'shutdown' }
if ($env:CINEPILOT_API_TOKEN) { $headers['Authorization'] = "Bearer $env:CINEPILOT_API_TOKEN" }

try {
    try { $health = Invoke-RestMethod "$base/health" -TimeoutSec 3 }
    catch { Write-Host 'CinePilot 后端未连接。'; exit 0 }
    if ($health.service -ne 'cinepilot-api') { throw "端口 $Port 上不是 CinePilot，已取消退出。" }
    try { $state = Invoke-RestMethod "$base/system/shutdown" -Headers $headers -TimeoutSec 5 }
    catch { throw '无法读取退出控制接口。旧版后端请在原控制台按 Ctrl+C。' }
    if (-not $state.available) { throw '旧启动方式不支持正常退出，请在原后端控制台按 Ctrl+C。' }
    if (-not $Yes) {
        $answer = Read-Host '退出 CinePilot 后端并停止其托管的空闲引擎？输入 Y 确认'
        if ($answer -ne 'Y') { Write-Host '已取消。'; exit 0 }
    }
    $result = Invoke-RestMethod "$base/system/shutdown" -Method Post -Headers $headers -ContentType 'application/json' -Body '{"confirm":true}' -TimeoutSec 10
    Write-Host $result.message
    for ($i = 0; $i -lt 120; $i++) {
        Start-Sleep -Seconds 1
        if ($state.pid -and -not (Get-Process -Id $state.pid -ErrorAction SilentlyContinue)) {
            Write-Host 'CinePilot 后端已退出。'; exit 0
        }
    }
    throw '退出尚未完成，请检查后端日志。未强制结束任何进程。'
} catch {
    Write-Host "退出失败：$($_.Exception.Message)"
    if ($_.ErrorDetails.Message) { Write-Host $_.ErrorDetails.Message }
    exit 1
}

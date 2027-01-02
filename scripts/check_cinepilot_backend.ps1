$ErrorActionPreference = 'Stop'
try {
    $health = Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/health' -TimeoutSec 3
    if ($health.service -ne 'cinepilot-api') { exit 1 }
    $api = Invoke-RestMethod 'http://127.0.0.1:8000/openapi.json' -TimeoutSec 5
    if ($api.paths.PSObject.Properties.Name -notcontains '/api/v1/shots/{shot_id}/generate-visual-prompt') { exit 1 }
    exit 0
} catch {
    exit 1
}

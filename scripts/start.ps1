$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
. "$PSScriptRoot\load-env.ps1"
foreach ($port in @(8000, 5173)) {
    if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) {
        throw "Port $port is busy. Stop the existing server first."
    }
}
if (-not (Test-Path frontend/node_modules/vite/bin/vite.js)) { throw 'Run scripts/setup.ps1 first.' }
$py = if (Test-Path .\.venv\Scripts\python.exe) { (Resolve-Path .\.venv\Scripts\python.exe).Path } else { (Get-Command python.exe).Source }
$api = Start-Process -FilePath $py -ArgumentList '-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8000' -WorkingDirectory (Resolve-Path backend) -WindowStyle Hidden -PassThru
$web = Invoke-WithoutExpresserSecrets {
    Start-Process -FilePath 'node.exe' -ArgumentList 'node_modules/vite/bin/vite.js','--host','127.0.0.1','--port','5173','--strictPort' -WorkingDirectory (Resolve-Path frontend) -WindowStyle Hidden -PassThru
}
@($api, $web) | ForEach-Object {
    @{ id=$_.Id; started=$_.StartTime.ToUniversalTime().Ticks.ToString(); name=$_.ProcessName }
} | ConvertTo-Json | Set-Content .expresser-pids.json
Write-Host 'Open http://127.0.0.1:5173'

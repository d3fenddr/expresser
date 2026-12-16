param(
    [string]$Database = '.tmp/phase3/live.sqlite',
    [string]$Ledger = '.tmp/phase3/shadow.sqlite',
    [string]$Study = '.tmp/phase3/registration-v1.json',
    [string]$Model = '.tmp/phase2/v2/shadow-model.json',
    [string[]]$Leagues = @('ffb1:2026', 'bl1:2026'),
    [string]$Inbox,
    [string]$Grants,
    [string]$OddsLinks
)

$root = Split-Path $PSScriptRoot -Parent
$priorPythonPath = $env:PYTHONPATH
Push-Location $root
try {
    $env:PYTHONPATH = 'backend'
    $python = Join-Path $root '.venv/Scripts/python.exe'
    $collector = @('-m', 'app.analytics.phase3_collect', 'cycle', '--database', $Database)
    foreach ($league in $Leagues) {
        $collector += @('--league', $league)
    }
    if ($Inbox) {
        if (-not $Grants) { throw 'An inbox requires a reviewed grant file.' }
        $collector += @('--inbox', $Inbox, '--grants', $Grants)
    }
    if ($OddsLinks) {
        $collector += @('--odds-links', $OddsLinks)
    }
    & $python @collector
    if ($LASTEXITCODE) { throw 'Prospective collection command failed.' }
    & $python -m app.analytics.phase3_study capture --study $Study --database $Database --ledger $Ledger --model $Model
    if ($LASTEXITCODE) { throw 'Prospective shadow capture failed.' }
} finally {
    $env:PYTHONPATH = $priorPythonPath
    Pop-Location
}

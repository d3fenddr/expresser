Set-Location (Split-Path $PSScriptRoot)
if (Test-Path .expresser-pids.json) {
    $records = Get-Content .expresser-pids.json -Raw | ConvertFrom-Json
    foreach ($record in $records) {
        if (!$record.started -or $record.name -notin @('python', 'node')) { continue }
        $process = Get-Process -Id $record.id -ErrorAction SilentlyContinue
        if ($process -and $process.ProcessName -eq $record.name -and
            $process.StartTime.ToUniversalTime().Ticks.ToString() -eq $record.started) {
            Stop-Process -InputObject $process
        }
    }
    Remove-Item -LiteralPath .expresser-pids.json
}

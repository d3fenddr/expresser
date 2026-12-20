$envFile = Join-Path (Split-Path $PSScriptRoot) '.env'
if (-not (Test-Path $envFile)) {
    $envFile = '.env'
}
if (Test-Path $envFile) {
    Get-Content $envFile -Encoding utf8 | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith('#') -and $line -match '^\s*([A-Za-z0-9_]+)=(.*)$') {
            [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2].Trim('"', "'"), 'Process')
        }
    }
}
if (-not $env:DATABASE_URL) {
    throw 'DATABASE_URL is not set in .env'
}
# Avoid waiting for IPv6 on Windows installations listening on IPv4 only.
$databaseUri = [uri]$env:DATABASE_URL
if ($databaseUri.Host -eq 'localhost' -and $databaseUri.Port -gt 0) {
    $listeners = @(Get-NetTCPConnection -LocalPort $databaseUri.Port -State Listen -ErrorAction SilentlyContinue)
    if ($listeners.LocalAddress -contains '127.0.0.1' -and $listeners.LocalAddress -notcontains '::1') {
        $env:DATABASE_URL = $env:DATABASE_URL.Replace('@localhost:', '@127.0.0.1:')
    }
}

# Installers and Vite should not inherit private backend configuration.
function Invoke-WithoutExpresserSecrets {
    param([Parameter(Mandatory)][scriptblock]$Command)
    $saved = @{}
    try {
        foreach ($name in @('DATABASE_URL', 'POSTGRES_PASSWORD', 'PGPASSWORD', 'EXPRESSER_PASSWORD_HASH',
                             'API_FOOTBALL_KEY', 'FOOTBALL_DATA_ORG_KEY', 'ODDS_API_KEY', 'EXPRESSER_TEST_PASSWORD')) {
            $value = [Environment]::GetEnvironmentVariable($name, 'Process')
            if ($null -ne $value) {
                $saved[$name] = $value
                [Environment]::SetEnvironmentVariable($name, $null, 'Process')
            }
        }
        & $Command
    } finally {
        foreach ($name in $saved.Keys) {
            [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process')
        }
    }
}

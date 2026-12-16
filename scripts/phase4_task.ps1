param(
    [Parameter(Mandatory, Position = 0)]
    [ValidateSet('Install', 'Status', 'Start', 'Stop', 'Remove')]
    [string]$Command
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$Name = 'Expresser Prospective'
$Identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$Python = Join-Path $Root '.venv\Scripts\pythonw.exe'
$WorkingDirectory = Join-Path $Root 'backend'
$Arguments = '-m app.analytics.phase4_operator cycle'
$Task = Get-ScheduledTask -TaskPath '\' -TaskName $Name -ErrorAction SilentlyContinue

if ($Task) {
    $Owner = $Task.Principal.UserId
    if ($Owner -ne $Identity.User.Value) {
        $Owner = ([Security.Principal.NTAccount]::new($Owner)).Translate([Security.Principal.SecurityIdentifier]).Value
    }
    if ($Owner -ne $Identity.User.Value -or $Task.Actions.Count -ne 1 -or
        $Task.Actions[0].Execute.Trim('"') -ne $Python -or $Task.Actions[0].Arguments -ne $Arguments -or
        $Task.Actions[0].WorkingDirectory -ne $WorkingDirectory) {
        throw 'An existing task has a different owner or action. It was left intact.'
    }
} elseif ($Command -ne 'Install') {
    throw 'The Expresser task has not been installed from this checkout.'
}

switch ($Command) {
    Install {
        if (!(Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Create and install the local .venv first.' }
        foreach ($Required in @('.tmp\phase3\registration-v1.json', '.tmp\phase3\live.sqlite',
                                '.tmp\phase3\shadow.sqlite', '.tmp\phase2\v2\shadow-model.json')) {
            if (!(Test-Path -LiteralPath (Join-Path $Root $Required) -PathType Leaf)) {
                throw "The existing private study file is required: $Required"
            }
        }
        if (!$Task) {
            $Action = New-ScheduledTaskAction -Execute $Python -Argument $Arguments -WorkingDirectory $WorkingDirectory
            $Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes 15)
            $Principal = New-ScheduledTaskPrincipal -UserId $Identity.User.Value -LogonType Interactive -RunLevel Limited
            $Settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
                -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
            Register-ScheduledTask -TaskPath '\' -TaskName $Name -Action $Action -Trigger $Trigger `
                -Principal $Principal -Settings $Settings -Description 'Collect Expresser prospective research while signed in.' | Out-Null
        } elseif ($Task.State -eq 'Disabled') {
            Enable-ScheduledTask -InputObject $Task | Out-Null
        }
        Get-ScheduledTaskInfo -TaskPath '\' -TaskName $Name
    }
    Status {
        $Task | Select-Object TaskName, State
        Get-ScheduledTaskInfo -InputObject $Task
    }
    Start { Start-ScheduledTask -InputObject $Task }
    Stop { Disable-ScheduledTask -InputObject $Task | Out-Null }
    Remove {
        if ($Task.State -eq 'Running') { throw 'Disable the task and let the active cycle finish before removing it.' }
        Unregister-ScheduledTask -InputObject $Task -Confirm:$false
    }
}

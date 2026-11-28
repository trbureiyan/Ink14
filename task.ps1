param(
    [Parameter(Mandatory)][ValidateSet('register','remove','verify')][string]$Action,
    [string]$PythonW,
    [string]$TestInstance
)
$ErrorActionPreference = 'Stop'
$name = 'INK14-Maintenance'
if ($TestInstance) {
    if ($TestInstance -cnotmatch '\A[0-9a-f]{32}\z') { throw 'Identificador de prueba no válido.' }
    $name = "INK14-Test-$TestInstance"
}
if (-not $PythonW) { $PythonW = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe' }
$expectedApp = Split-Path (Split-Path (Split-Path $PythonW))
$arguments = '"{0}" check' -f (Join-Path $expectedApp 'launch.pyw')
$previous = Get-ScheduledTask -TaskName $name -TaskPath '\' -ErrorAction SilentlyContinue
if ($previous) {
    $actions = @($previous.Actions)
    if ($actions.Count -ne 1 -or $actions[0].Execute -ne $PythonW -or
        $actions[0].Arguments -ne $arguments -or $actions[0].WorkingDirectory -ne $expectedApp) {
        throw 'La tarea existente no pertenece a esta instalación.'
    }
}
if ($Action -eq 'verify') { return }
if ($Action -eq 'remove') {
    if ($previous) {
        Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false
    }
    return
}
$PythonW = (Get-Item -LiteralPath $PythonW).FullName
$launcher = (Get-Item -LiteralPath (Join-Path $PSScriptRoot 'launch.pyw')).FullName
$current = [Security.Principal.WindowsIdentity]::GetCurrent()
$sid = $current.User.Value
$logon = New-ScheduledTaskTrigger -AtLogOn -User $current.Name
$anchor = (Get-Date).AddMinutes(4)
if ($previous) {
    $trigger = $previous.Triggers | Where-Object { $_.Repetition.Interval -eq 'PT4H' } | Select-Object -First 1
    if ($trigger.StartBoundary) { $anchor = ([DateTimeOffset]::Parse($trigger.StartBoundary)).LocalDateTime }
}
$repeat = New-ScheduledTaskTrigger -Once -At $anchor -RepetitionInterval (New-TimeSpan -Hours 4)
$run = New-ScheduledTaskAction -Execute $PythonW -Argument ('"{0}" check' -f $launcher) -WorkingDirectory $PSScriptRoot
$who = New-ScheduledTaskPrincipal -UserId $sid -LogonType Interactive -RunLevel Limited
$opts = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $name -TaskPath '\' -Action $run -Trigger @($logon,$repeat) -Principal $who `
    -Settings $opts -Description 'INK / 14: comprobación local de mantenimiento' -Force | Out-Null

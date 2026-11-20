param(
    [Parameter(Mandatory=$true)][ValidatePattern('^btc-assessment-[a-f0-9]{12}$')][string]$Container,
    [switch]$AllowStop,
    [int]$DeadlineSeconds = 930
)
$ErrorActionPreference = 'Stop'
# Validate and freeze the target ID before monitoring or stopping anything.
$target = (docker inspect $Container | ConvertFrom-Json)[0]
if ($LASTEXITCODE -ne 0 -or $target.Config.Labels.'com.mlops.assessment' -ne 'true') {
    throw 'Target is not a labelled disposable assessment container'
}
$targetId = $target.Id
$started = [datetime]::Parse($target.State.StartedAt).ToUniversalTime()
$previous = 0L
function Stop-Assessment([string]$reason) {
    Write-Output ('Assessment stop condition: ' + $reason)
    if ($AllowStop) { docker stop --time 10 $targetId | Out-Null }
    throw 'Assessment halted; preserve its logs and output. No other container was targeted.'
}
while ($true) {
    $state = (docker inspect $targetId | ConvertFrom-Json)[0].State
    if ($state.OOMKilled) { Stop-Assessment 'OOM killed' }
    if (-not $state.Running) {
        Write-Output ('Assessment exited with code ' + $state.ExitCode)
        if ($state.ExitCode -ne 0) { throw 'Assessment failed' }
        break
    }
    $os = Get-CimInstance Win32_OperatingSystem
    $windowsMiB = $os.FreePhysicalMemory / 1024
    $probe = @'
import json,pathlib
c=pathlib.Path('/sys/fs/cgroup')
m={line.split(':')[0]:int(line.split()[1]) for line in pathlib.Path('/proc/meminfo').read_text().splitlines() if line.startswith('MemAvailable:')}
print(json.dumps({'current':int((c/'memory.current').read_text()),'peak':int((c/'memory.peak').read_text()),'events':(c/'memory.events').read_text(),'availableMiB':m['MemAvailable']/1024}))
'@
    $sample = $probe | docker exec -i $targetId python - | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { Stop-Assessment 'Memory probe failed' }
    $current = [long]$sample.current
    Write-Output ('WindowsMiB={0:N0} DockerAvailableMiB={1:N0} AssessmentMiB={2:N1} PeakMiB={3:N1}' -f $windowsMiB,$sample.availableMiB,($current/1MB),($sample.peak/1MB))
    if ($windowsMiB -lt 700) { Stop-Assessment 'Windows available RAM below 700 MiB' }
    if ($sample.availableMiB -lt 700) { Stop-Assessment 'Docker available RAM below 700 MiB' }
    if ($current -gt (768MB * 0.85) -and $current -gt $previous) { Stop-Assessment 'Memory above 85 percent and rising' }
    if ($sample.events -match '(?m)^oom(?:_kill|_group_kill)? [1-9]') { Stop-Assessment 'OOM counter increased' }
    $unhealthy = @(docker ps --filter health=unhealthy --format '{{.Names}}')
    if ($unhealthy.Count -gt 0) { Stop-Assessment 'Container health failure' }
    if (((Get-Date).ToUniversalTime() - $started).TotalSeconds -gt $DeadlineSeconds) { Stop-Assessment 'Deadline exceeded' }
    $previous = $current
    Start-Sleep -Seconds 5
}

# Ensures the local Docker engine is reachable before Compose deploy steps.
# On Windows self-hosted runners Docker Desktop can be installed but stopped
# after a reboot or signed-out session; restart it and wait for the engine pipe.
#
# GitHub Actions kills process-tree children when a job ends. Starting Docker
# Desktop with Start-Process leaves it in that tree, so the runner terminates
# Docker (and WSL) during post-job cleanup and takes production offline with a
# Cloudflare 502. Launch Desktop through a one-shot scheduled task instead so
# it outlives the job.

param(
  [int]$TimeoutSeconds = 180,
  [int]$PollSeconds = 5
)

$ErrorActionPreference = "Stop"
$script:DockerDesktopTaskName = "StakesEnsureDockerDesktop"

function Test-DockerEngine {
  $nativeErrorActionPreference = $ErrorActionPreference
  try {
    $ErrorActionPreference = "Continue"
    $null = & docker version --format "{{.Server.Version}}" 2>&1
    return ($LASTEXITCODE -eq 0)
  } finally {
    $ErrorActionPreference = $nativeErrorActionPreference
  }
}

function Get-DockerDesktopPath {
  $desktopCandidates = @(
    (Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "Docker\Docker\Docker Desktop.exe")
  )
  foreach ($path in $desktopCandidates) {
    if (Test-Path -LiteralPath $path) {
      return $path
    }
  }
  return $null
}

function Start-DockerDesktopDetached {
  param([Parameter(Mandatory = $true)][string]$Path)

  $alreadyRunning = Get-Process -Name "Docker Desktop" -ErrorAction SilentlyContinue
  if ($null -ne $alreadyRunning) {
    return
  }

  Write-Host "Starting Docker Desktop via scheduled task (detached from Actions job tree)"
  $action = New-ScheduledTaskAction -Execute $Path
  $principal = New-ScheduledTaskPrincipal `
    -UserId $env:USERNAME `
    -LogonType Interactive `
    -RunLevel Highest
  $settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero)
  Register-ScheduledTask `
    -TaskName $script:DockerDesktopTaskName `
    -Action $action `
    -Principal $principal `
    -Settings $settings `
    -Force | Out-Null
  Start-ScheduledTask -TaskName $script:DockerDesktopTaskName
}

function Start-DockerEngineAttempt {
  $serviceNames = @(
    "com.docker.service",
    "docker",
    "Docker Desktop Service"
  )
  foreach ($name in $serviceNames) {
    $service = Get-Service -Name $name -ErrorAction SilentlyContinue
    if ($null -eq $service) {
      continue
    }
    if ($service.Status -ne "Running") {
      Write-Host "Starting Windows service $name"
      Start-Service -Name $name -ErrorAction SilentlyContinue
    }
  }

  $desktopPath = Get-DockerDesktopPath
  if ($null -ne $desktopPath) {
    Start-DockerDesktopDetached -Path $desktopPath
  }
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
  throw "docker CLI is not on PATH"
}

if (Test-DockerEngine) {
  Write-Host "Docker engine is already reachable"
  exit 0
}

Write-Host "Docker engine is not reachable; attempting to start it"
Start-DockerEngineAttempt

$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
while ((Get-Date) -lt $deadline) {
  if (Test-DockerEngine) {
    Write-Host "Docker engine is reachable"
    exit 0
  }
  Start-Sleep -Seconds $PollSeconds
  Start-DockerEngineAttempt
}

Write-Host "Docker engine still unreachable; collecting diagnostics"
try {
  Get-Service -Name "*docker*" -ErrorAction SilentlyContinue |
    Format-Table -AutoSize Name, Status, StartType |
    Out-String |
    Write-Host
} catch {
  Write-Host "Unable to list docker services: $($_.Exception.Message)"
}
try {
  Get-Process -Name "Docker Desktop","com.docker.backend","dockerd" -ErrorAction SilentlyContinue |
    Format-Table -AutoSize Name, Id, Path |
    Out-String |
    Write-Host
} catch {
  Write-Host "Unable to list docker processes: $($_.Exception.Message)"
}
$nativeErrorActionPreference = $ErrorActionPreference
try {
  $ErrorActionPreference = "Continue"
  & docker version 2>&1 | Out-String | Write-Host
} finally {
  $ErrorActionPreference = $nativeErrorActionPreference
}

throw @"
Docker engine did not become reachable within ${TimeoutSeconds}s.
Confirm Docker Desktop (or the Docker Engine service) is running on this host
and that the GitHub Actions runner account can access npipe:////./pipe/docker_engine
(typically membership in the local docker-users group).
Do not start Docker Desktop under the Actions job process tree; post-job cleanup
will terminate it and take production offline.
"@

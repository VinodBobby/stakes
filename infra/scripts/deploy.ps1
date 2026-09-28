param(
  [switch]$DopplerContextLoaded
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $repoRoot

function Get-EnvOrDefault {
  param(
    [Parameter(Mandatory = $true)][string]$Name,
    [Parameter(Mandatory = $true)][string]$Default
  )

  $value = [Environment]::GetEnvironmentVariable($Name)
  if ([string]::IsNullOrWhiteSpace($value)) {
    return $Default
  }
  return $value
}

function Require-Env {
  param([Parameter(Mandatory = $true)][string]$Name)

  $value = [Environment]::GetEnvironmentVariable($Name)
  if ([string]::IsNullOrWhiteSpace($value)) {
    throw "$Name is required in production"
  }
  return $value
}

function Normalize-ApiHostname {
  param([Parameter(Mandatory = $true)][string]$Value)

  $hostname = $Value.Trim()
  if ($hostname -match "^https?://") {
    $uri = $null
    if (-not [Uri]::TryCreate($hostname, [UriKind]::Absolute, [ref]$uri)) {
      throw "API_HOSTNAME must be a hostname or an HTTP(S) origin"
    }
    if ($uri.AbsolutePath -notin @("", "/") -or $uri.Query -or $uri.Fragment) {
      throw "API_HOSTNAME must not include a path, query, or fragment"
    }
    $hostname = $uri.Authority
  }

  if ([string]::IsNullOrWhiteSpace($hostname) -or $hostname -match "[\s/?#]") {
    throw "API_HOSTNAME must be a hostname without a path, query, or fragment"
  }
  return $hostname
}

function Invoke-Compose {
  param(
    [Parameter(Mandatory = $true, Position = 0)][string[]]$Arguments
  )

  $dockerArguments = @("compose") + $script:composeFiles + $Arguments
  & docker @dockerArguments
  $status = $LASTEXITCODE
  if ($status -ne 0) {
    throw "Docker Compose failed with status ${status}: docker $($dockerArguments -join ' ')"
  }
}

function Invoke-ComposeCapture {
  param(
    [Parameter(Mandatory = $true, Position = 0)][string[]]$Arguments
  )

  $dockerArguments = @("compose") + $script:composeFiles + $Arguments
  $nativeErrorActionPreference = $ErrorActionPreference
  try {
    # Windows PowerShell 5 wraps native stderr as NativeCommandError when it is
    # redirected. Docker Compose writes normal progress to stderr, so determine
    # failure from its exit code instead.
    $ErrorActionPreference = "Continue"
    $output = @(& docker @dockerArguments 2>&1)
    $status = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $nativeErrorActionPreference
  }
  if ($status -ne 0) {
    throw "Docker Compose failed with status ${status}: docker $($dockerArguments -join ' ')`n$($output -join "`n")"
  }
  return $output
}

function Get-DatabaseUser {
  param([Parameter(Mandatory = $true)][string]$Url)

  $authority = $Url -replace "^[^:]+://", ""
  if ($authority -eq $Url -or $authority -notmatch "@") {
    throw "Database URL must include a user and host"
  }
  $userInfo = ($authority -split "@", 2)[0]
  if ([string]::IsNullOrWhiteSpace($userInfo)) {
    throw "Database URL must include a user"
  }
  return ($userInfo -split ":", 2)[0]
}

function Validate-DatabaseUrlRoles {
  $appUser = Require-Env "POSTGRES_APP_USER"
  $migrationUser = Require-Env "POSTGRES_MIGRATION_USER"
  $runtimeUrl = Require-Env "DOCKER_DATABASE_URL"
  $migrationUrl = Require-Env "DOCKER_DATABASE_MIGRATION_URL"
  $runtimeUser = Get-DatabaseUser $runtimeUrl
  $migrationUrlUser = Get-DatabaseUser $migrationUrl

  if ($appUser -eq $migrationUser) {
    throw "POSTGRES_APP_USER and POSTGRES_MIGRATION_USER must be different roles"
  }
  if ($runtimeUser -eq $migrationUrlUser) {
    throw "Database URLs must use different runtime and migration roles"
  }
  if ($runtimeUser -ne $appUser) {
    throw "DOCKER_DATABASE_URL must use POSTGRES_APP_USER"
  }
  if ($migrationUrlUser -ne $migrationUser) {
    throw "DOCKER_DATABASE_MIGRATION_URL must use POSTGRES_MIGRATION_USER"
  }
}

function Get-ImageDigest {
  param([Parameter(Mandatory = $true)][string]$ImageRef)

  $inspectOutput = @(& docker buildx imagetools inspect $ImageRef)
  if ($LASTEXITCODE -ne 0) {
    throw "Unable to inspect published image $ImageRef"
  }
  foreach ($line in $inspectOutput) {
    if ([string]$line -match "^\s*Digest:\s+(sha256:[0-9a-f]{64})\s*$") {
      return $matches[1]
    }
  }
  throw "Published image $ImageRef did not expose an immutable sha256 digest"
}

function Verify-Images {
  $imagePrefix = $env:IMAGE_PREFIX
  $imageTag = $env:IMAGE_TAG
  $verifySignatures = Get-EnvOrDefault "VERIFY_IMAGE_SIGNATURES" "true"
  $environment = Get-EnvOrDefault "STAKES_ENVIRONMENT" "production"
  $issuer = Get-EnvOrDefault "COSIGN_CERTIFICATE_OIDC_ISSUER" "https://token.actions.githubusercontent.com"
  $identity = Get-EnvOrDefault "COSIGN_CERTIFICATE_IDENTITY_REGEXP" "^https://github.com/VinodBobby/stakes/.github/workflows/ci.yml@refs/heads/main$"

  if ($environment -eq "production" -and $verifySignatures -ne "true") {
    throw "VERIFY_IMAGE_SIGNATURES must be true in production"
  }
  if ($verifySignatures -eq "true" -and -not (Get-Command cosign -ErrorAction SilentlyContinue)) {
    throw "cosign is required to verify production images"
  }

  foreach ($service in @("api", "worker")) {
    $imageRef = "$imagePrefix/$service`:$imageTag"
    $digestName = if ($service -eq "api") { "API_IMAGE_DIGEST" } else { "WORKER_IMAGE_DIGEST" }
    $digest = [Environment]::GetEnvironmentVariable($digestName)
    if ([string]::IsNullOrWhiteSpace($digest)) {
      $digest = Get-ImageDigest $imageRef
    }
    if ($digest -notmatch "^sha256:[0-9a-f]{64}$") {
      throw "$service image must resolve to an immutable sha256 digest"
    }

    if ($verifySignatures -eq "true") {
      & cosign verify `
        --certificate-oidc-issuer $issuer `
        --certificate-identity-regexp $identity `
        "$imageRef@$digest" | Out-Null
      if ($LASTEXITCODE -ne 0) {
        throw "Cosign signature verification failed for $imageRef@$digest"
      }
    }

    $imageVariable = if ($service -eq "api") { "API_IMAGE" } else { "WORKER_IMAGE" }
    [Environment]::SetEnvironmentVariable($imageVariable, "$imagePrefix/$service@$digest", "Process")
  }
}

function Remove-ExpiredBackups {
  param(
    [Parameter(Mandatory = $true)][string]$Directory,
    [Parameter(Mandatory = $true)][string]$Pattern
  )

  $retentionText = Get-EnvOrDefault "POSTGRES_BACKUP_RETENTION_DAYS" "14"
  if ($Pattern -eq "stakes_*.rdb") {
    $retentionText = Get-EnvOrDefault "REDIS_BACKUP_RETENTION_DAYS" "14"
  }
  $retentionDays = 0
  if (-not [int]::TryParse($retentionText, [ref]$retentionDays) -or $retentionDays -lt 0) {
    return
  }
  $cutoff = (Get-Date).AddDays(-$retentionDays)
  Get-ChildItem -LiteralPath $Directory -File -Filter $Pattern -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTime -lt $cutoff } |
    Remove-Item -Force
}

function Copy-ComposeFile {
  param(
    [Parameter(Mandatory = $true)][string]$Service,
    [Parameter(Mandatory = $true)][string]$ContainerPath,
    [Parameter(Mandatory = $true)][string]$Destination
  )

  $destinationDirectory = Split-Path -Parent $Destination
  $containerFileName = Split-Path -Leaf $ContainerPath
  $copiedPath = Join-Path $destinationDirectory $containerFileName
  if (Test-Path -LiteralPath $copiedPath) {
    Remove-Item -LiteralPath $copiedPath -Force
  }
  Invoke-Compose @("cp", ("{0}:{1}" -f $Service, $ContainerPath), $destinationDirectory)
  if (-not (Test-Path -LiteralPath $copiedPath)) {
    throw "Docker Compose did not copy $Service`:$ContainerPath to $destinationDirectory"
  }
  Move-Item -LiteralPath $copiedPath -Destination $Destination -Force
}

function Backup-Postgres {
  param([Parameter(Mandatory = $true)][string]$Timestamp)

  $directory = [IO.Path]::GetFullPath((Get-EnvOrDefault "POSTGRES_BACKUP_DIR" ".docker-data/backups/postgres"))
  New-Item -ItemType Directory -Force -Path $directory | Out-Null
  $fileName = "stakes_$Timestamp.dump"
  $destination = Join-Path $directory $fileName
  $temporary = "$destination.tmp.$PID"
  $containerPath = "/tmp/$fileName"
  try {
    Invoke-Compose @(
      "exec", "-T", "postgres", "pg_dump", "-U", $env:POSTGRES_MIGRATION_USER,
      "-d", $env:POSTGRES_DB, "--format=custom", "--no-owner", "--no-privileges",
      "--file=$containerPath"
    )
    Invoke-Compose @("exec", "-T", "postgres", "pg_restore", "--list", $containerPath) | Out-Null
    Copy-ComposeFile "postgres" $containerPath $temporary
    if ((Get-Item -LiteralPath $temporary).Length -eq 0) {
      throw "Postgres backup is empty: $destination"
    }
    Move-Item -LiteralPath $temporary -Destination $destination -Force
    Remove-ExpiredBackups $directory "stakes_*.dump"
  } finally {
    if (Test-Path -LiteralPath $temporary) {
      Remove-Item -LiteralPath $temporary -Force
    }
    try { Invoke-Compose @("exec", "-T", "postgres", "rm", "-f", $containerPath) } catch { }
  }
}

function Backup-Redis {
  param([Parameter(Mandatory = $true)][string]$Timestamp)

  $directory = [IO.Path]::GetFullPath((Get-EnvOrDefault "REDIS_BACKUP_DIR" ".docker-data/backups/redis"))
  New-Item -ItemType Directory -Force -Path $directory | Out-Null
  $fileName = "stakes_$Timestamp.rdb"
  $destination = Join-Path $directory $fileName
  $temporary = "$destination.tmp.$PID"
  $containerPath = "/tmp/$fileName"
  try {
    Invoke-Compose @("exec", "-T", "redis", "redis-cli", "--rdb", $containerPath)
    Invoke-Compose @("exec", "-T", "redis", "redis-check-rdb", $containerPath) | Out-Null
    Copy-ComposeFile "redis" $containerPath $temporary
    if ((Get-Item -LiteralPath $temporary).Length -eq 0) {
      throw "Redis backup is empty: $destination"
    }
    Move-Item -LiteralPath $temporary -Destination $destination -Force
    Remove-ExpiredBackups $directory "stakes_*.rdb"
  } finally {
    if (Test-Path -LiteralPath $temporary) {
      Remove-Item -LiteralPath $temporary -Force
    }
    try { Invoke-Compose @("exec", "-T", "redis", "rm", "-f", $containerPath) } catch { }
  }
}

function Invoke-SmokeCheck {
  $apiHostname = Normalize-ApiHostname (Require-Env "API_HOSTNAME")
  $baseUrl = (Get-EnvOrDefault "API_BASE_URL" "https://localhost").TrimEnd("/")
  $readyUrl = "$baseUrl/health/ready"
  $hostHeader = Normalize-ApiHostname (Get-EnvOrDefault "API_HOST_HEADER" $apiHostname)
  $retries = [int](Get-EnvOrDefault "SMOKE_CHECK_RETRIES" "30")
  $interval = [int](Get-EnvOrDefault "SMOKE_CHECK_INTERVAL_SECONDS" "2")
  $previousCertificateValidationCallback = [System.Net.ServicePointManager]::ServerCertificateValidationCallback
  [System.Net.ServicePointManager]::ServerCertificateValidationCallback = { $true }
  try {
    for ($attempt = 1; $attempt -le $retries; $attempt++) {
      try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri $readyUrl -Headers @{ Host = $hostHeader } -TimeoutSec 10
        if ($response.StatusCode -eq 200) {
          return
        }
      } catch {
        $lastError = $_.Exception.Message
      }
      Start-Sleep -Seconds $interval
    }
  } finally {
    [System.Net.ServicePointManager]::ServerCertificateValidationCallback = $previousCertificateValidationCallback
  }
  throw "API readiness check failed after $retries attempts: $readyUrl ($lastError)"
}

$env:API_IMAGE = "$($env:IMAGE_PREFIX)/api:$($env:IMAGE_TAG)"
$env:WORKER_IMAGE = "$($env:IMAGE_PREFIX)/worker:$($env:IMAGE_TAG)"
$env:COMPOSE_PROJECT_NAME = Get-EnvOrDefault "COMPOSE_PROJECT_NAME" "stakes"
$env:STAKES_ENVIRONMENT = Get-EnvOrDefault "STAKES_ENVIRONMENT" "production"
$env:VERIFY_IMAGE_SIGNATURES = Get-EnvOrDefault "VERIFY_IMAGE_SIGNATURES" "true"
$env:DEPLOY_SERVICES = Get-EnvOrDefault "DEPLOY_SERVICES" "api worker"
$env:API_HOSTNAME = Normalize-ApiHostname (Require-Env "API_HOSTNAME")

if ([string]::IsNullOrWhiteSpace($env:IMAGE_TAG)) {
  throw "IMAGE_TAG is required"
}
if ([string]::IsNullOrWhiteSpace($env:IMAGE_PREFIX)) {
  throw "IMAGE_PREFIX is required, for example ghcr.io/owner/repo"
}
if ($env:STAKES_ENVIRONMENT -eq "production" -and (Get-EnvOrDefault "MIGRATION_COMPATIBILITY_CHECK" "true") -ne "true") {
  throw "MIGRATION_COMPATIBILITY_CHECK must be true in production"
}

$services = $env:DEPLOY_SERVICES -split "\s+" | Where-Object { $_ }
foreach ($service in $services) {
  if ($service -notin @("api", "worker")) {
    throw "Unsupported deploy service: $service"
  }
}
if ($services.Count -eq 0) {
  throw "DEPLOY_SERVICES must include api, worker, or both"
}

$script:composeFiles = @(
  "-f", "infra/docker-compose.yml",
  "-f", "infra/docker-compose.production.yml"
)
$trafficPromoted = $false
$migrationEnvFile = $null

try {
  Validate-DatabaseUrlRoles
  Verify-Images
  Invoke-Compose @("pull", "api", "worker")
  Invoke-Compose @("up", "-d", "--wait", "postgres", "redis")
  $drainTimeout = Get-EnvOrDefault "DRAIN_TIMEOUT_SECONDS" "30"
  Invoke-Compose @("stop", "--timeout", $drainTimeout, "caddy", "api", "worker")
  Invoke-Compose @("exec", "-T", "postgres", "/usr/local/bin/provision-production.sh")

  $timestamp = Get-EnvOrDefault "BACKUP_TIMESTAMP" ([DateTime]::UtcNow.ToString("yyyyMMddTHHmmssZ"))
  Backup-Postgres $timestamp
  Backup-Redis $timestamp

  $migrationUrl = Require-Env "DOCKER_DATABASE_MIGRATION_URL"
  $migrationEnvFile = Join-Path $env:TEMP "stakes-migration-$PID.env"
  $utf8NoBom = New-Object System.Text.UTF8Encoding -ArgumentList $false
  [IO.File]::WriteAllText($migrationEnvFile, "DATABASE_MIGRATION_URL=$migrationUrl`n", $utf8NoBom)
  $migrationArguments = @("run", "--rm", "--no-deps", "--env-from-file", $migrationEnvFile, "api")

  if ((Get-EnvOrDefault "MIGRATION_COMPATIBILITY_CHECK" "true") -eq "true") {
    $heads = Invoke-ComposeCapture ($migrationArguments + @("alembic", "heads"))
    $headLines = @($heads | Where-Object { [string]$_ -match "\(head\)$" })
    if ($headLines.Count -ne 1) {
      throw "Expected exactly one Alembic migration head; found $($headLines.Count)."
    }
    $null = Invoke-ComposeCapture ($migrationArguments + @("alembic", "history"))
  }
  Invoke-Compose ($migrationArguments + @("alembic", "upgrade", "head"))
  Invoke-Compose @("exec", "-T", "postgres", "/usr/local/bin/provision-production.sh")
  Invoke-Compose @("up", "-d", "--wait", "api", "worker")
  Invoke-Compose @("exec", "-T", "api", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health/ready', timeout=5).read()")
  Invoke-Compose @("exec", "-T", "worker", "python", "-m", "app.main", "--healthcheck")
  Invoke-Compose @("exec", "-T", "redis", "redis-cli", "ping")
  $trafficPromoted = $true
  Invoke-Compose @("up", "-d", "--wait", "caddy")
  Invoke-SmokeCheck
  & docker image prune -af --filter "label=org.opencontainers.image.source=https://github.com/VinodBobby/stakes" 2>$null
  & docker system df
} catch {
  if ($trafficPromoted) {
    try { Invoke-Compose @("stop", "--timeout", (Get-EnvOrDefault "DRAIN_TIMEOUT_SECONDS" "30"), "caddy") } catch { }
  }
  try { Invoke-Compose @("ps") } catch { }
  throw
} finally {
  if ($migrationEnvFile -and (Test-Path -LiteralPath $migrationEnvFile)) {
    Remove-Item -LiteralPath $migrationEnvFile -Force
  }
}

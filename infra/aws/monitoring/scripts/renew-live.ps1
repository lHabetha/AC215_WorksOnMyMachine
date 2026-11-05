$ErrorActionPreference='Stop'
$configFile=Join-Path $PSScriptRoot '../.local/live/launcher.json'
if (-not (Test-Path -LiteralPath $configFile)) { throw 'Start the local LIVE dashboard once before using this renewal shortcut.' }
$config=Get-Content -Raw -LiteralPath $configFile|ConvertFrom-Json
& $config.python (Join-Path $PSScriptRoot 'live.py') renew --secrets-dir $config.secrets_dir
if ($LASTEXITCODE -ne 0) { throw 'Renewal needs attention. Sign into the Earthgrep AWS profile and try again.' }

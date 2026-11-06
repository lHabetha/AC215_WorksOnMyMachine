$ErrorActionPreference = 'Stop'
$configPath = Join-Path $PSScriptRoot '../.local/live/launcher.json'
if (-not (Test-Path -LiteralPath $configPath)) {
    throw 'The initial restricted monitoring credential setup has not been completed.'
}
$config = Get-Content -Raw -LiteralPath $configPath | ConvertFrom-Json
$toolsPath = Split-Path -Parent $config.secrets_dir
$tunnelScript = Join-Path $toolsPath 'start-live-db-tunnel.ps1'
$probe = [System.Net.Sockets.TcpClient]::new()
$listening = $false
try {
    $pending = $probe.ConnectAsync('127.0.0.1',15433)
    $listening = $pending.Wait(1500) -and $probe.Connected
} catch { } finally { $probe.Dispose() }
if (-not $listening) {
    if (-not (Test-Path -LiteralPath $tunnelScript)) {
        throw 'Private connection helper is missing. Use the monitoring runbook to restore the SSM tunnel.'
    }
    & $tunnelScript
    if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) { throw 'The private database connection could not be opened.' }
    Start-Sleep -Seconds 5
}
$liveScript = Join-Path $PSScriptRoot 'live.py'
& $config.python $liveScript start --secrets-dir $config.secrets_dir
if ($LASTEXITCODE -ne 0) {
    throw 'Monitoring could not start. Check Docker; if AWS access expired, run aws login --profile earthgrep and try again.'
}
$arguments = '"' + $liveScript + '" watch --secrets-dir "' + $config.secrets_dir + '"'
$runTag = [Guid]::NewGuid().ToString('N').Substring(0,8)
Start-Process -FilePath $config.python -ArgumentList $arguments -WindowStyle Hidden -RedirectStandardOutput (Join-Path $toolsPath "live-renewal-$runTag.stdout.log") -RedirectStandardError (Join-Path $toolsPath "live-renewal-$runTag.stderr.log") | Out-Null
Write-Output 'Earthgrep monitoring is ready: http://127.0.0.1:3301/d/eg-operations'
Write-Output 'Keep Docker running. The separate local demo remains at port 3300.'

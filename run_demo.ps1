$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Push-Location $ProjectRoot
try {
    $env:PYTHONPATH = (Join-Path $ProjectRoot 'src') + ';' + (Join-Path $ProjectRoot '.vendor')
    python -m anime_reddit_video.cli demo --config config.yaml
}
finally {
    Pop-Location
}

param([string]$InputFile)
$ErrorActionPreference = 'Stop'
try {
    python checker.py $InputFile *> $null
    if ($LASTEXITCODE -ne 0) { throw "checker exited with $LASTEXITCODE" }
} catch {
    Write-Host "check step failed"
    exit 1
}
exit 0

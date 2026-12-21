
param([string]$Path)
$ErrorActionPreference = 'Stop'
# Validate a small key=value service config.
$lines = Get-Content -Path $Path
foreach ($l in $lines) {
    if ($l -match '^\s*#' -or $l -match '^\s*$') { continue }
    if ($l -match '^([a-z_]+)=(.+)$') {
        $key = $Matches[1]
        $val = $Matches[2]
        if ($key -in @('port', 'retries', 'timeout')) {
            $n = [int]::Parse($val)
            Write-Output "$key=$n"
        } else {
            Write-Output "$key is $val"
        }
    } else {
        throw "malformed line: $l"
    }
}


$ErrorActionPreference = 'Stop'
$pick = Get-Random -Maximum 3
switch ($pick) {
    0 {
        Write-Output "contacting upstream"
        throw "upstream timed out while fetching prices"
    }
    1 {
        $limit = [int]::Parse("not-a-number")
        Write-Output "limit=$limit"
    }
    default {
        Write-Output "completed ok"
    }
}

# Restore a Neo4j database from a neo4j-admin dump (Dockerized stack).
# WARNING: overwrites the target database. Take a fresh backup first.
# Usage:  ./scripts/restore_neo4j.ps1 -DumpFile ./backups/neo4j-YYYYMMDD_HHMMSS.dump

param(
    [Parameter(Mandatory = $true)][string]$DumpFile,
    [string]$Database = "neo4j",
    [string]$Container = "ai-neo4j"
)

$ErrorActionPreference = "Stop"
if (-not (Test-Path $DumpFile)) { throw "Dump file not found: $DumpFile" }

$dumpDir = (Resolve-Path -LiteralPath (Split-Path -Parent $DumpFile)).Path
$dumpName = Split-Path -Leaf $DumpFile

# neo4j-admin load expects <database>.dump in --from-path; stage a copy with that name
$staging = Join-Path $dumpDir "_restore_stage"
New-Item -ItemType Directory -Force -Path $staging | Out-Null
Copy-Item $DumpFile (Join-Path $staging "$Database.dump") -Force

Write-Host "Stopping $Container ..."
docker stop $Container | Out-Null

Write-Host "Loading dump '$dumpName' into '$Database' ..."
docker run --rm `
    --volumes-from $Container `
    -v "${staging}:/backups" `
    neo4j:5.15-community `
    neo4j-admin database load $Database --from-path=/backups --overwrite-destination=true

Write-Host "Restarting $Container ..."
docker start $Container | Out-Null
Remove-Item -Recurse -Force $staging
Write-Host "Restore complete."

# Full Neo4j backup via neo4j-admin dump (Dockerized stack).
# Stops the neo4j container, dumps the database, then restarts it.
# Usage:  ./scripts/backup_neo4j.ps1 [-Database neo4j] [-OutDir ./backups]

param(
    [string]$Database = "neo4j",
    [string]$OutDir = "./backups",
    [string]$Container = "ai-neo4j"
)

$ErrorActionPreference = "Stop"
$ts = Get-Date -Format "yyyyMMdd_HHmmss"
$abs = (Resolve-Path -LiteralPath ".").Path
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$absOut = (Resolve-Path -LiteralPath $OutDir).Path

Write-Host "Stopping $Container ..."
docker stop $Container | Out-Null

Write-Host "Dumping database '$Database' ..."
docker run --rm `
    --volumes-from $Container `
    -v "${absOut}:/backups" `
    neo4j:5.15-community `
    neo4j-admin database dump $Database --to-path=/backups --overwrite-destination=true

# neo4j-admin writes <database>.dump; tag it with a timestamp copy
$src = Join-Path $absOut "$Database.dump"
if (Test-Path $src) {
    Copy-Item $src (Join-Path $absOut "$Database-$ts.dump") -Force
    Write-Host "Backup saved: $absOut\$Database-$ts.dump"
}

Write-Host "Restarting $Container ..."
docker start $Container | Out-Null
Write-Host "Done."

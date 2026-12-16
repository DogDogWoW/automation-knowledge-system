
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Dist)

$ErrorActionPreference = 'Stop'
$distPath = (Resolve-Path -LiteralPath $Dist).Path
$work = Join-Path (Split-Path -Parent $distPath) ('install-smoke-' + [guid]::NewGuid().ToString('N'))
$previousPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = $null
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
New-Item -ItemType Directory -Path $work | Out-Null
Push-Location -LiteralPath $work
try {
    $artifacts = Get-ChildItem -LiteralPath $distPath -File | Where-Object { $_.Name -match '(\.whl|\.tar\.gz)$' }
    if (@($artifacts).Count -ne 2) { throw 'Expected one wheel and one sdist' }
    foreach ($archive in $artifacts) {
        $kind = if ($archive.Extension -eq '.whl') { 'wheel' } else { 'sdist' }
        $venv = Join-Path $work $kind
        New-Item -ItemType Directory -Path (Join-Path $work ($kind+"-state")) | Out-Null
        python -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw "Could not create the $kind environment" }
        $interpreter = Join-Path $venv 'Scripts/python.exe'
        & $interpreter -m pip --disable-pip-version-check install -c (Join-Path $distPath 'knowledge-requirements.lock') $archive.FullName
        if ($LASTEXITCODE -ne 0) { throw "$kind install failed" }
        & $interpreter -m pip check
        if ($LASTEXITCODE -ne 0) { throw "$kind dependency check failed" }
        $skills = Join-Path $work "$kind-skills"
        & (Join-Path $venv 'Scripts/automation-knowledge.exe') skill --output $skills
        if ($LASTEXITCODE -ne 0) { throw "$kind Skill export failed" }
        & (Join-Path $venv 'Scripts/automation-knowledge.exe') skill --output $skills
        if ($LASTEXITCODE -ne 0) { throw "$kind repeat Skill export failed" }
        $expected = Join-Path $PSScriptRoot '../skills/automation-knowledge-system'
        foreach ($file in Get-ChildItem -LiteralPath $expected -File -Recurse) {
            $relative = [IO.Path]::GetRelativePath($expected, $file.FullName)
            $copy = Join-Path $skills "automation-knowledge-system/$relative"
            if ((Get-FileHash -LiteralPath $copy).Hash -ne (Get-FileHash -LiteralPath $file.FullName).Hash) {
                throw "$kind Skill differs from source"
            }
        }
        Push-Location -LiteralPath (Join-Path $work ($kind+"-state"))
        & $interpreter -c 'from pathlib import Path; from automation_knowledge_system import BUNDLED; from automation_knowledge_system.engine import KnowledgeEngine; engine=KnowledgeEngine(Path.cwd() / "index.sqlite", BUNDLED); engine.rebuild(); assert {"driver.core", "framework.core", "game.dnf", "game.signal_garden"} <= {entry["id"] for entry in engine.list_packages()}'
        Pop-Location
        if ($LASTEXITCODE -ne 0) { throw "$kind installed package smoke test failed" }
    }
} finally {
    Pop-Location
    $env:PYTHONPATH = $previousPythonPath
}

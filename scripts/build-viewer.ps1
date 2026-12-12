$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$viewer = Join-Path $root 'src\ascxconv\startup'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
if (!(Test-Path -LiteralPath $compiler)) {
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework/v4.0.30319/csc.exe'
}
if (!(Test-Path -LiteralPath $compiler)) {
    throw 'The Windows .NET Framework C# compiler is missing.'
}

& $compiler /nologo /optimize+ /platform:anycpu /target:exe "/out:$viewer\console.exe" "$viewer\console.cs"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

param(
    [string]$OutputPath
)

$ErrorActionPreference = 'Stop'

$groupRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$repoRoot = (Resolve-Path (Join-Path $groupRoot '..\..')).Path
if (-not $OutputPath) {
    $OutputPath = Join-Path $repoRoot 'LabMonitor.exe'
}

$cscCandidates = @(
    'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe',
    'C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe'
)
$csc = $cscCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $csc) {
    throw 'csc.exe was not found in the .NET Framework directory.'
}

$source = Join-Path $groupRoot 'launcher\LabMonitorLauncher.cs'
& $csc /nologo /codepage:65001 /target:winexe /optimize+ /reference:System.dll /reference:System.Windows.Forms.dll "/out:$OutputPath" $source
if ($LASTEXITCODE -ne 0) {
    throw "Launcher compilation failed (exit $LASTEXITCODE)"
}

$item = Get-Item -LiteralPath $OutputPath
Write-Output ("built {0} ({1} bytes)" -f $item.FullName, $item.Length)

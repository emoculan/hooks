param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Arguments
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
& 'python' (Join-Path $root 'bin\agent_memory.py') install @Arguments
exit $LASTEXITCODE

param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[A-Za-z0-9_][A-Za-z0-9_.-]*@[A-Za-z0-9][A-Za-z0-9_.-]*$')]
    [string]$Target,
    [Parameter(Mandatory)]
    [ValidatePattern('^/[A-Za-z0-9_./-]+$')]
    [string]$Folder,
    [string]$SettingsFile
)

$ErrorActionPreference = 'Stop'
$sshOptions = @('-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8')
$root = Split-Path -Parent $PSScriptRoot
$workerDir = Join-Path $root 'worker'
$files = @('beijing.py', 'observations.py', 'catalog.json', 'config.py', 'registry.py', 'evidence.py', 'infer.py', 'dispatch.py', 'settings.example.json', 'verify_initial.py')
$sourceFiles = $files | ForEach-Object { Join-Path $workerDir $_ }

ssh @sshOptions $Target "umask 077; mkdir -p $Folder"
if ($LASTEXITCODE -ne 0) { throw 'SSH could not prepare the worker directory.' }

if ($SettingsFile) {
    $settingsPath = (Resolve-Path -LiteralPath $SettingsFile).Path
    scp @sshOptions $settingsPath "${Target}:$Folder/settings.json"
    if ($LASTEXITCODE -ne 0) { throw 'Worker settings upload failed.' }
}

scp @sshOptions @sourceFiles "${Target}:$Folder/"
if ($LASTEXITCODE -ne 0) { throw 'Worker upload failed.' }

'{"operation":"health"}' | ssh @sshOptions $Target "python3 -B $Folder/dispatch.py"
if ($LASTEXITCODE -ne 0) { throw 'Worker health check failed.' }

param([string[]]$Tasks = @('assembleGeneralDebug','assemblePsxDebug'))
$ErrorActionPreference = 'Stop'
$buildRoot = $PSScriptRoot
$env:JAVA_HOME = (Get-ChildItem -Directory "$buildRoot\tools\jdk-*" | Select-Object -First 1).FullName
$env:JAVA_TOOL_OPTIONS = '-Djdk.net.unixdomain.tmpdir="' + "$buildRoot\tmp" + '"'
New-Item -ItemType Directory -Force "$buildRoot\tmp" | Out-Null
& "$buildRoot\tools\gradle-8.9\bin\gradle.bat" -p $buildRoot @Tasks --console=plain --no-daemon 2>&1 | Tee-Object -FilePath "$buildRoot\build-log.txt"
exit $LASTEXITCODE

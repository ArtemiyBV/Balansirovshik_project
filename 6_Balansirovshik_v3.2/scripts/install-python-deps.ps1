$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Root '.venv'
if (-not (Test-Path (Join-Path $Venv 'Scripts/python.exe'))) {
    py -m venv $Venv
}
$Python = Join-Path $Venv 'Scripts/python.exe'
$Requirements = Join-Path $Root 'requirements.txt'
$Wheelhouse = Join-Path $Root 'wheelhouse'
$Common = @('-m','pip','install','--disable-pip-version-check','--retries','3','--timeout','60')
if ((Test-Path $Wheelhouse) -and (Get-ChildItem $Wheelhouse -Filter '*.whl' -ErrorAction SilentlyContinue)) {
    & $Python @Common '--no-index' '--find-links' $Wheelhouse '-r' $Requirements
    if ($LASTEXITCODE -eq 0) { exit 0 }
    Write-Warning 'Локального wheelhouse недостаточно; пробую зеркала.'
}
$Indexes = @('https://pypi.org/simple','https://pypi.tuna.tsinghua.edu.cn/simple','https://mirrors.aliyun.com/pypi/simple/')
foreach ($Index in $Indexes) {
    Write-Host "Пробую репозиторий: $Index"
    & $Python @Common '--index-url' $Index '-r' $Requirements
    if ($LASTEXITCODE -eq 0) { exit 0 }
}
throw 'Не удалось установить зависимости. Проверьте доступ к репозиториям или подготовьте wheelhouse.'

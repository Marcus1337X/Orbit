param([string]$OutputDirectory)

$ErrorActionPreference = 'Stop'
$runtime = Join-Path $env:LOCALAPPDATA 'Orbit\runtime'

function Install-OrbitArchive {
    param([string]$Name, [string]$Url, [string]$Sha256, [string]$Executable)

    $destination = Join-Path $runtime $Name
    $target = Join-Path $destination $Executable
    if (Test-Path -LiteralPath $target -PathType Leaf) { return $target }
    if (Test-Path -LiteralPath $destination) { throw "运行目录不完整。$destination" }

    $stageName = [Guid]::NewGuid().ToString('N')
    $stage = Join-Path $runtime $stageName
    $null = New-Item -ItemType Directory -Path $stage
    try {
        $archive = Join-Path $stage "$Name.zip"
        $files = Join-Path $stage 'files'
        $null = New-Item -ItemType Directory -Path $files
        Write-Host "正在下载 $Name…"
        & curl.exe --fail --location --retry 2 --connect-timeout 15 --silent --show-error --output $archive $Url
        if ($LASTEXITCODE -ne 0) { throw "无法下载 $Name。" }
        if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $Sha256) {
            throw "$Name 安装包校验失败。"
        }
        & tar.exe -xf $archive -C $files
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath (Join-Path $files $Executable) -PathType Leaf)) {
            throw "无法解压 $Name。"
        }
        Move-Item -LiteralPath $files -Destination $destination
        return $target
    }
    finally {
        $resolvedStage = (Resolve-Path -LiteralPath $stage).Path
        $resolvedRuntime = (Resolve-Path -LiteralPath $runtime).Path
        if ($resolvedStage -eq (Join-Path $resolvedRuntime $stageName)) {
            Remove-Item -LiteralPath $resolvedStage -Recurse -Force
        }
    }
}

$mutex = New-Object System.Threading.Mutex($false, 'Local\OrbitBootstrap')
$locked = $false
try {
    try { $locked = $mutex.WaitOne() }
    catch [System.Threading.AbandonedMutexException] { $locked = $true }
    $null = New-Item -ItemType Directory -Path $runtime -Force
    $uv = Install-OrbitArchive -Name 'uv-0.14.0' `
        -Url 'https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-pc-windows-msvc.zip' `
        -Sha256 '4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f' `
        -Executable 'uv.exe'
    $kernel = Install-OrbitArchive -Name 'chromix-v159.0.8154.58' `
        -Url 'https://github.com/xiaozhou26/Chromix/releases/download/v159.0.8154.58/chromix-win-x64.zip' `
        -Sha256 '448943ebdc6ab4bcfa8b4b44330a3de37ade285bd23427c70ac8f58884e7dc23' `
        -Executable 'chromix\chrome.exe'

    $env:UV_PROJECT_ENVIRONMENT = Join-Path $runtime 'venv'
    $env:UV_NO_MODIFY_PATH = '1'
    & $uv sync --project $PSScriptRoot --locked --no-dev --python 3.12 --no-progress
    if ($LASTEXITCODE -ne 0) { throw '无法安装 Python 依赖。' }
    if ($OutputDirectory) {
        $python = Join-Path $env:UV_PROJECT_ENVIRONMENT 'Scripts\python.exe'
        Push-Location -LiteralPath $PSScriptRoot
        try {
            & $python -B -m orbit.visual
            if ($LASTEXITCODE -ne 0) { throw '无法准备视觉定位模型。' }
        }
        finally { Pop-Location }
        $base = & $python -c 'import sys;print(sys.base_prefix)'
        if ($LASTEXITCODE -ne 0) { throw '无法定位 Python 运行环境。' }
        $output = New-Item -ItemType Directory -Path $OutputDirectory
        $pythonDir = Join-Path $output.FullName 'python'
        Copy-Item -LiteralPath $base -Destination $pythonDir -Recurse
        Copy-Item -Path "$env:UV_PROJECT_ENVIRONMENT\Lib\site-packages\*" -Destination "$pythonDir\Lib\site-packages" -Recurse
        Copy-Item -LiteralPath (Split-Path -Parent $kernel) -Destination $output.FullName -Recurse
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'orbit') -Destination $output.FullName -Recurse -Exclude '__pycache__','*.pyc'
        $launcher = @(
            '@echo off'
            'cd /d "%~dp0"'
            'start "" "python\pythonw.exe" -EsB -m orbit "%~dp0chromix\chrome.exe"'
        )
        Set-Content -LiteralPath (Join-Path $output.FullName 'Start-Orbit.bat') -Value $launcher -Encoding ascii
    }
}
catch {
    Write-Host "Orbit 准备失败。$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}

param(
    [switch]$CpuOnly,
    [string]$VenvPath = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "=== Whisper Easy Setup ===" -ForegroundColor Cyan

# 1. Check ffmpeg
$ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
if (-not $ffmpeg) {
    Write-Host "ERROR: ffmpeg not found on PATH. Install it first (e.g. winget install Gyan.FFmpeg)." -ForegroundColor Red
    exit 1
}
Write-Host "[OK] ffmpeg: $($ffmpeg.Source)" -ForegroundColor Green

# 2. Locate existing virtual environment or create .venv
$resolvedVenv = $null
$candidates = @()
if ($VenvPath) { $candidates += $VenvPath }
if ($env:WHISPER_VENV) { $candidates += $env:WHISPER_VENV }
$candidates += (Join-Path $RepoRoot ".venv")
$candidates += (Join-Path (Split-Path -Parent $RepoRoot) "whisper-env")

foreach ($cand in $candidates) {
    $pyExe = Join-Path $cand "Scripts\python.exe"
    if (Test-Path -LiteralPath $pyExe) {
        $resolvedVenv = (Resolve-Path -LiteralPath $cand).Path
        break
    }
}

$createdNew = $false
if ($resolvedVenv) {
    Write-Host "[OK] Reusing Python environment: $resolvedVenv" -ForegroundColor Green
} else {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pyCmd) {
        Write-Host "ERROR: python not found on PATH. Install Python 3.10-3.13." -ForegroundColor Red
        exit 1
    }
    $resolvedVenv = Join-Path $RepoRoot ".venv"
    Write-Host "Creating virtual environment: $resolvedVenv"
    & $pyCmd.Source -m venv $resolvedVenv
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: Failed to create virtual environment." -ForegroundColor Red
        exit 1
    }
    $createdNew = $true
}

$venvPy = Join-Path $resolvedVenv "Scripts\python.exe"

# 3. Check dependencies (safe under PS 5.1 ErrorActionPreference=Stop)
$depsOk = $false
if (-not $createdNew) {
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $venvPy -c "import faster_whisper, numpy, webview" 2>$null
    $depsOk = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = $prevPref
}

if ($createdNew -or -not $depsOk) {
    Write-Host "Installing Python dependencies..."
    & $venvPy -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { exit 1 }

    & $venvPy -m pip install -r (Join-Path $RepoRoot "requirements.txt")
    if ($LASTEXITCODE -ne 0) { exit 1 }

    if (-not $CpuOnly) {
        Write-Host "Installing NVIDIA CUDA 12 runtime packages (use -CpuOnly to skip)..."
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & $venvPy -m pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
        $cudaExit = $LASTEXITCODE
        $ErrorActionPreference = $prevPref
        if ($cudaExit -ne 0) {
            Write-Host "WARNING: Could not install CUDA packages; app will run in CPU/int8 mode." -ForegroundColor Yellow
        }
    }
} else {
    Write-Host "[OK] Required Python packages are already installed." -ForegroundColor Green
}

# 4. Final verification (including CUDA DLL paths)
$env:PYTHONPATH = $RepoRoot
& $venvPy -c "import importlib.metadata, faster_whisper, numpy, webview, ctranslate2; from src.engine import _configure_cuda_dlls; _configure_cuda_dlls(); print('faster-whisper', faster_whisper.__version__, '| pywebview', importlib.metadata.version('pywebview'), '| cuda_devices:', ctranslate2.get_cuda_device_count())"
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Package verification failed." -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "Ready! Double-click whisper-easy.cmd to launch the app." -ForegroundColor Green
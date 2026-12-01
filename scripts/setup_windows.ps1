# lecture-summarizer Windows 설치 스크립트
#
# 사용법 (프로젝트 폴더에서 PowerShell 실행):
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
#
# 하는 일
#   1. 프로그램 설치: Python 3.11, FFmpeg, Deno (winget, 이미 있으면 건너뜀)
#   2. 가상환경(.venv) 생성 + 패키지 설치 (requirements.txt, 테스트된 버전)
#   3. DB 준비: PostgreSQL 17 설치(없을 때만) + 사용자 opensw / 비밀번호 opensw / DB opensw
#   4. 음성 인식 기본값을 CPU로 설정 (GPU 오류 방지, 이슈 #25)
#   5. OCR · 음성 인식 모델 미리 받기 (첫 실행이 멈춘 것처럼 보이는 문제 방지)
#   6. 점검: 샘플 데이터 · DB 저장/조회
# 여러 번 실행해도 안전합니다. 이미 된 단계는 건너뜁니다.

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot          # 프로젝트 최상위 폴더
Set-Location $Root
$env:PYTHONUTF8 = "1"                             # 한글 경로 · 출력 인코딩 오류 방지

$PgSuperPassword = "opensw"                       # PostgreSQL 관리자 비밀번호 (README 직접 설치 방법과 동일)
$DbUrl = "postgresql://opensw:opensw@localhost:5432/opensw"

function Step($msg) { Write-Host "`n=== $msg ===" -ForegroundColor Cyan }
function Ok($msg)   { Write-Host "  [OK] $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "  [확인 필요] $msg" -ForegroundColor Yellow }
function Fail($msg) {
    Write-Host "`n[실패] $msg" -ForegroundColor Red
    Write-Host "위 메시지를 캡처해서 팀 채널에 올려 주세요."
    exit 1
}
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}
function Find-Psql {
    $p = Get-ChildItem "C:\Program Files\PostgreSQL\*\bin\psql.exe" -ErrorAction SilentlyContinue |
         Sort-Object FullName -Descending | Select-Object -First 1
    if ($p) { return $p.FullName }
    $c = Get-Command psql -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    return $null
}

if ($env:CONDA_DEFAULT_ENV) {
    Warn "conda($env:CONDA_DEFAULT_ENV)가 켜져 있습니다. 이 스크립트는 .venv만 사용하므로 그대로 진행합니다."
}
if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
    Fail "winget이 없습니다. Microsoft Store에서 '앱 설치 관리자(App Installer)'를 설치한 뒤 다시 실행하세요."
}

# 1. 프로그램 설치 ----------------------------------------------------------
Step "1/6 프로그램 설치 (Python 3.11, FFmpeg, Deno)"

function Get-Python311 {
    # py 런처 → 기본 설치 경로 순서로 Python 3.11 실행 파일을 찾는다
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $exe = py -3.11 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $exe) { return "$exe".Trim() }
    }
    foreach ($c in @("$env:LOCALAPPDATA\Programs\Python\Python311\python.exe", "C:\Program Files\Python311\python.exe")) {
        if (Test-Path $c) { return $c }
    }
    return $null
}

$Py311 = Get-Python311
if ($Py311) { Ok "Python 3.11 있음 ($Py311)" }
else {
    Write-Host "  [설치] Python 3.11"
    winget install -e --id Python.Python.3.11 --scope user --accept-source-agreements --accept-package-agreements
    Refresh-Path
    $Py311 = Get-Python311
    if (-not $Py311) { Fail "Python 3.11 설치 확인 실패. 터미널을 새로 열고 다시 실행하세요." }
}

foreach ($app in @(@{Id = "Gyan.FFmpeg"; Cmd = "ffmpeg"}, @{Id = "DenoLand.Deno"; Cmd = "deno"})) {
    if (Get-Command $app.Cmd -ErrorAction SilentlyContinue) { Ok "$($app.Cmd) 있음" }
    else {
        Write-Host "  [설치] $($app.Id)"
        winget install -e --id $app.Id --accept-source-agreements --accept-package-agreements
    }
}

Refresh-Path
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { Fail "FFmpeg를 찾을 수 없습니다. 터미널을 새로 열고 다시 실행하세요." }

# 2. 가상환경 + 패키지 --------------------------------------------------------
Step "2/6 가상환경(.venv) + 패키지 설치 (처음엔 5~15분)"
$py = Join-Path $Root ".venv\Scripts\python.exe"
if (Test-Path $py) {
    $ver = & $py -c "import sys; print('%d.%d' % sys.version_info[:2])"
    if ($ver -ne "3.11") {
        Warn ".venv가 Python $ver 로 만들어져 있어 .venv_old 로 옮기고 새로 만듭니다."
        if (Test-Path ".venv_old") { Remove-Item ".venv_old" -Recurse -Force }
        Rename-Item ".venv" ".venv_old"
    }
}
if (-not (Test-Path $py)) { & $Py311 -m venv .venv }
if (-not (Test-Path $py)) { Fail ".venv 생성 실패" }
& $py -m pip install --upgrade pip --quiet
& $py -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { Fail "패키지 설치 실패 (인터넷 연결 · 디스크 공간 확인)" }
Ok "패키지 설치 완료"

# 3. DB 만들기 ---------------------------------------------------------------
Step "3/6 DB 준비 (PostgreSQL · opensw)"
$env:DATABASE_URL = $DbUrl
& $py -c "import psycopg; psycopg.connect('$DbUrl', connect_timeout=5).close()" 2>$null
if ($LASTEXITCODE -eq 0) { Ok "DB 연결 이미 됨 (Docker 또는 기존 설치)" }
else {
    $NewPostgres = $false
    if (-not (Find-Psql)) {
        Write-Host "  [설치] PostgreSQL 17 (관리자 권한 창이 뜨면 '예')"
        winget install -e --id PostgreSQL.PostgreSQL.17 --accept-source-agreements --accept-package-agreements `
            --override "--mode unattended --unattendedmodeui none --superpassword $PgSuperPassword --serverport 5432"
        $NewPostgres = $true
        Start-Sleep -Seconds 5
    }
    $psql = Find-Psql
    if (-not $psql) { Fail "PostgreSQL 설치 확인 실패. 터미널을 새로 열고 다시 실행하세요." }
    $env:PGPASSWORD = $PgSuperPassword
    & $psql -w -U postgres -h localhost -tAc "SELECT 1" 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0 -and -not $NewPostgres) {
        Write-Host "  PostgreSQL 관리자(postgres) 비밀번호를 입력하세요. (설치할 때 정한 비밀번호)"
        $sec = Read-Host "  비밀번호" -AsSecureString
        $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
            [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
    }
    $hasRole = & $psql -w -U postgres -h localhost -tAc "SELECT 1 FROM pg_roles WHERE rolname='opensw'"
    if ($LASTEXITCODE -ne 0) { Fail "PostgreSQL 접속 실패 (비밀번호 또는 서비스 실행 여부 확인)" }
    if ("$hasRole".Trim() -ne "1") { & $psql -w -U postgres -h localhost -c "CREATE ROLE opensw LOGIN PASSWORD 'opensw'" | Out-Null }
    $hasDb = & $psql -w -U postgres -h localhost -tAc "SELECT 1 FROM pg_database WHERE datname='opensw'"
    if ("$hasDb".Trim() -ne "1") { & $psql -w -U postgres -h localhost -c "CREATE DATABASE opensw OWNER opensw" | Out-Null }
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    & $py -c "import psycopg; psycopg.connect('$DbUrl', connect_timeout=5).close()"
    if ($LASTEXITCODE -ne 0) { Fail "DB 생성 후에도 연결 실패" }
    Ok "DB 생성 완료"
}

# 4. 음성 인식 기본값 ------------------------------------------------------------
Step "4/6 음성 인식 설정 (CPU 기본값)"
if ([Environment]::GetEnvironmentVariable("WHISPER_DEVICE", "User")) {
    Ok "WHISPER_DEVICE 이미 설정됨: $([Environment]::GetEnvironmentVariable('WHISPER_DEVICE', 'User'))"
} else {
    [Environment]::SetEnvironmentVariable("WHISPER_DEVICE", "cpu", "User")
    [Environment]::SetEnvironmentVariable("WHISPER_COMPUTE_TYPE", "int8", "User")
    [Environment]::SetEnvironmentVariable("WHISPER_MODEL", "small", "User")
    Ok "WHISPER_DEVICE=cpu, WHISPER_COMPUTE_TYPE=int8, WHISPER_MODEL=small"
}
$env:WHISPER_DEVICE = [Environment]::GetEnvironmentVariable("WHISPER_DEVICE", "User")
$env:WHISPER_COMPUTE_TYPE = [Environment]::GetEnvironmentVariable("WHISPER_COMPUTE_TYPE", "User")
$env:WHISPER_MODEL = [Environment]::GetEnvironmentVariable("WHISPER_MODEL", "User")

# 5. 모델 미리 받기 ---------------------------------------------------------------
Step "5/6 OCR · 음성 인식 모델 미리 받기 (처음 한 번, 약 1GB)"
& $py -c "import easyocr; easyocr.Reader(['ko', 'en'], gpu=False, verbose=False); print('  EasyOCR 모델 OK')"
& $py -c "import os; from faster_whisper import WhisperModel; WhisperModel(os.getenv('WHISPER_MODEL') or 'small', device='cpu', compute_type='int8'); print('  Whisper 모델 OK')"
if ($LASTEXITCODE -ne 0) { Warn "모델 미리 받기 실패. 첫 실행 때 자동으로 다시 받습니다." }

# 6. 점검 ------------------------------------------------------------------------
Step "6/6 점검"
& $py -m common.schema | Out-Null
if ($LASTEXITCODE -eq 0) { Ok "샘플 데이터 형식" } else { Fail "python -m common.schema 실패" }
$check = & $py -m app.storage 2>&1 | Out-String
if ($check -match "True") { Ok "DB 저장 · 조회" } else { Write-Host $check; Fail "DB 저장 · 조회 점검 실패" }

Write-Host "`n설치 완료!" -ForegroundColor Green
Write-Host "  웹 화면 실행:   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_web.ps1"
Write-Host "  터미널로 실행:  .\.venv\Scripts\python.exe pipeline.py `"<YouTube URL>`""

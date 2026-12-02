# 웹 화면 실행: http://127.0.0.1:8000
# 사용법 (프로젝트 폴더에서):
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_web.ps1
# 종료: 터미널에서 Ctrl + C

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$env:PYTHONUTF8 = "1"
$py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "먼저 설치 스크립트를 실행하세요: scripts\setup_windows.ps1" -ForegroundColor Red
    exit 1
}

# setup_windows.ps1 이 저장한 음성 인식 설정을 이 터미널에도 적용 (터미널을 새로 열지 않아도 되게)
foreach ($k in "WHISPER_DEVICE", "WHISPER_COMPUTE_TYPE", "WHISPER_MODEL", "DATABASE_URL") {
    $v = [Environment]::GetEnvironmentVariable($k, "User")
    if ($v) { Set-Item -Path "Env:$k" -Value $v }
}

# 서버가 뜰 시간을 조금 기다린 뒤 브라우저 열기
Start-Process powershell -WindowStyle Hidden -ArgumentList "-NoProfile", "-Command", "Start-Sleep -Seconds 4; Start-Process 'http://127.0.0.1:8000'"

Write-Host "웹 서버 시작: http://127.0.0.1:8000  (종료: Ctrl + C)" -ForegroundColor Green
& $py -m uvicorn app.main:app --host 127.0.0.1 --port 8000

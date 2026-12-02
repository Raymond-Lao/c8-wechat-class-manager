# 独立验收脚本（Windows PowerShell 5.1+ / PowerShell 7+）
#
# 目的：让**别人**（同学、助教、评审）在 60 秒内独立复现全部结论，而不是听我说。
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts/verify_all.ps1
#   powershell -ExecutionPolicy Bypass -File scripts/verify_all.ps1 -SkipStress
#
# 注意：本文件必须保存为 UTF-8 **带 BOM**，否则 Windows PowerShell 会把中文按 GBK 解码。

param(
    [switch]$SkipStress,
    [switch]$OpenDashboard
)

# 原生工具会往 stderr 写进度；EAP=Stop 会让脚本误判为失败。
# 正确性由下面的 $LASTEXITCODE 判定，而不是错误流。
$ErrorActionPreference = "Continue"

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONIOENCODING = "utf-8"
$env:WCM_LOG_LEVEL = "WARNING"

$python = if ($env:WCM_PYTHON) { $env:WCM_PYTHON } else { "python" }
$failed = 0

function Step($name, $block) {
    Write-Host ""
    Write-Host "== $name" -ForegroundColor Cyan
    $global:LASTEXITCODE = 0
    & $block
    if ($LASTEXITCODE -ne 0) {
        Write-Host "   FAILED: $name (exit $LASTEXITCODE)" -ForegroundColor Red
        $script:failed++
    } else {
        Write-Host "   ok" -ForegroundColor Green
    }
}

Step "1/7 pipeline（L1–L4 全链路）" { & $python -m wcm.cli pipeline | Out-Null }
Step "2/7 单元测试（168 用例）" { & $python -m unittest discover -s tests -q }
Step "3/7 验收检查（24 项）" { & $python -m wcm.cli verify | Select-Object -Last 3 }
Step "4/7 分类器校准（误差分析）" {
    # 不要用 -First 直接接原生输出：提前关闭管道会杀掉进程，$LASTEXITCODE 变成 -1
    $calibration = & $python -m wcm.cli calibrate --labels data/labels.jsonl --output docs/CALIBRATION.md
    $calibration | Select-Object -First 8
}
if (-not $SkipStress) {
    Step "5/7 降级与压测" {
        $stress = & $python -m wcm.cli stress
        $stress | Select-Object -First 12
    }
} else {
    Write-Host ""
    Write-Host "== 5/7 降级与压测  [skipped]" -ForegroundColor DarkYellow
}
Step "6/7 脱敏往返（隐私-可用性）" {
    & $python -m wcm.cli redact --out-dir data/redacted | Out-Null
    $env:WCM_STUDENTS = "data/redacted/students.json"
    $env:WCM_TEACHERS = "data/redacted/teachers.json"
    try { & $python -m wcm.cli pipeline --messages data/redacted/messages.jsonl | Out-Null }
    finally { Remove-Item Env:WCM_STUDENTS, Env:WCM_TEACHERS -ErrorAction SilentlyContinue }
}
Step "7/7 Skill manifest 校验" { & $python -m wcm.cli skills }

Write-Host ""
if ($failed -eq 0) {
    Write-Host "ALL CHECKS PASSED" -ForegroundColor Green
    Write-Host "产物：data/out/ ｜ 验收：docs/VERIFICATION.md ｜ 压测：docs/STRESS.md ｜ 校准：docs/CALIBRATION.md"
    if ($OpenDashboard) {
        Start-Process "docs/dashboard_snapshot.html"
    }
} else {
    Write-Host "$failed STEP(S) FAILED" -ForegroundColor Red
    exit 1
}

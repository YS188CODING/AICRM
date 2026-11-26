# 线上体检：不用 SSH，直接对公网地址做验收（部署完/明天演示前各跑一次）
# 用法：pwsh deploy/verify-live.ps1
#       pwsh deploy/verify-live.ps1 -BaseUrl http://43.142.166.28:8000 -Shot
param(
  [string]$BaseUrl = "http://43.142.166.28:8000",
  [switch]$Shot
)

$pages = @(
  @{p = "/";                name = "看板首页"},
  @{p = "/accounts";        name = "客户"},
  @{p = "/opportunities";   name = "商机"},
  @{p = "/visits";          name = "拜访"}
)
$apis = @(
  @{p = "/api/dashboard/summary"; name = "看板接口"},
  @{p = "/api/opportunities?limit=3"; name = "商机列表"},
  @{p = "/api/opportunities/stats"; name = "商机统计"}
)

Write-Output "== $BaseUrl =="
$fail = 0

foreach ($x in $pages) {
  try {
    $r = Invoke-WebRequest -Uri ($BaseUrl + $x.p) -TimeoutSec 15 -UseBasicParsing
    $title = if ($r.Content -match "<title>([^<]*)</title>") { $matches[1] } else { "-" }
    Write-Output ("OK   {0,-10} {1}  {2}  {3}KB  {4}" -f $x.name, $x.p, $r.StatusCode, [math]::Round($r.Content.Length/1KB), $title)
  } catch {
    Write-Output ("FAIL {0,-10} {1}  {2}" -f $x.name, $x.p, $_.Exception.Message); $fail++
  }
}

foreach ($x in $apis) {
  try {
    $r = Invoke-WebRequest -Uri ($BaseUrl + $x.p) -TimeoutSec 15 -UseBasicParsing
    $head = $r.Content.Substring(0, [Math]::Min(120, $r.Content.Length)) -replace "`r`n", " "
    Write-Output ("OK   {0,-10} {1}  {2}  {3}" -f $x.name, $x.p, $r.StatusCode, $head)
  } catch {
    Write-Output ("FAIL {0,-10} {1}  {2}" -f $x.name, $x.p, $_.Exception.Message); $fail++
  }
}

if ($Shot) {
  $out = Join-Path $PSScriptRoot "..\docs\screens\live-home.png"
  $edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
  & $edge --headless=new --force-device-scale-factor=2 --disable-gpu `
    --user-data-dir="$env:TEMP\e_live" --window-size=520,1260 `
    --virtual-time-budget=15000 --screenshot="$out" $BaseUrl 2>$null | Out-Null
  if (Test-Path $out) { Write-Output ("截图：$out  " + (Get-Item $out).Length + "B") }
}

Write-Output ("`n结果：{0} 项失败" -f $fail)
if ($fail -gt 0) { exit 1 }

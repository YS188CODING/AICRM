# 从 Windows 本机一键把演示版推到腾讯云轻量（43.142.166.28）
#
# 前置（只需做一次）：把私钥解锁进 ssh-agent，脚本后面就不用再输口令
#   Start-Service ssh-agent
#   ssh-add C:\Users\inner\.ssh\etia_deploy      # 这里输入一次私钥口令
#
# 用法（仓库根目录，PowerShell 7）：
#   pwsh deploy/deploy-from-windows.ps1
#   pwsh deploy/deploy-from-windows.ps1 -Check    # 只体检，不部署
#
param(
  [string]$HostIp = "43.142.166.28",
  [string]$User = "ubuntu",
  [string]$KeyPath = "$env:USERPROFILE\.ssh\etia_deploy",
  [int]$Port = 8000,
  [switch]$Check
)

$ErrorActionPreference = "Stop"
$git = "C:\Program Files\Git\cmd\git.exe"
$repo = (Resolve-Path "$PSScriptRoot\..").Path
Set-Location $repo

function Step($t) { Write-Output "`n==> $t" }

Step "0/4 检查 SSH 通道"
$probe = & ssh -o BatchMode=yes -o ConnectTimeout=8 "$User@$HostIp" "echo ssh-ok" 2>&1
if ($probe -notmatch "ssh-ok") {
  Write-Output "SSH 不通：$probe"
  Write-Output "多半是私钥带口令、ssh-agent 里没有。先执行："
  Write-Output "  Start-Service ssh-agent; ssh-add $KeyPath"
  exit 1
}
Write-Output "SSH 通了"

if ($Check) {
  Step "体检"
  & ssh "$User@$HostIp" "sudo systemctl is-active etia-crm; curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:$Port/api/dashboard/summary"
  exit 0
}

Step "1/4 打包当前 HEAD"
$tar = Join-Path $env:TEMP "crm-deploy.tar.gz"
& $git archive --format=tar.gz -o $tar HEAD
Write-Output ("包大小 " + [math]::Round((Get-Item $tar).Length / 1MB, 2) + " MB")

Step "2/4 上传"
& scp $tar "${User}@${HostIp}:/tmp/crm-deploy.tar.gz"

Step "3/4 服务器解包 + 跑部署脚本"
& ssh "$User@$HostIp" "sudo mkdir -p /opt/etia-crm && sudo tar xzf /tmp/crm-deploy.tar.gz -C /opt/etia-crm && cd /opt/etia-crm && sudo APP_USER=$User bash deploy/demo-lite.sh"

Step "4/4 结果"
& ssh "$User@$HostIp" "systemctl is-active etia-crm; curl -s -o /dev/null -w 'summary=%{http_code}\n' http://127.0.0.1:$Port/api/dashboard/summary"
Write-Output "`n演示地址：http://${HostIp}:${Port}/  （端口 $Port 需在腾讯云控制台防火墙放行）"

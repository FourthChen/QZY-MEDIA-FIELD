# 把本地仓库推送到 GitHub（使用随项目附带的 MinGit，无需系统安装 git）
#
# 用法（在 media-field 目录下）：
#   powershell -ExecutionPolicy Bypass -File scripts/push_to_github.ps1 -RepoUrl https://github.com/<用户名>/<仓库名>.git
#
# 如果你的仓库里已经有内容（README、License 等），加 -Force 覆盖远端 main 分支（谨慎使用）：
#   ... -RepoUrl <url> -Force
#
param(
  [Parameter(Mandatory = $true)][string]$RepoUrl,
  [string]$Branch = "main",
  [switch]$Force
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

$candidates = @(
  (Join-Path $root "..\tools\git\cmd\git.exe"),
  (Join-Path $root "..\..\tools\git\cmd\git.exe"),
  "C:\Program Files\Git\cmd\git.exe",
  "C:\Program Files (x86)\Git\cmd\git.exe"
)
$git = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $git) {
  $cmd = Get-Command git -ErrorAction SilentlyContinue
  if ($cmd) { $git = $cmd.Source }
}
if (-not $git) {
  Write-Error "找不到 git。请安装 Git，或把 MinGit 放到工作区 tools\git\ 下。"
}

Write-Host "使用 git: $git"
& $git -C $root remote remove origin 2>$null | Out-Null
& $git -C $root remote add origin $RepoUrl
& $git -C $root branch --set-upstream-to "origin/$Branch" 2>$null | Out-Null

$pushArgs = @("-C", $root, "push", "-u", "origin", $Branch)
if ($Force) { $pushArgs += "--force" }
& $git @pushArgs
if ($LASTEXITCODE -ne 0) {
  Write-Host ""
  Write-Host "推送失败：如果远端仓库非空，可先执行 git pull --rebase，或用 -Force 覆盖。" -ForegroundColor Yellow
  exit $LASTEXITCODE
}

Write-Host ""
Write-Host "推送成功。请到仓库 Settings → Pages → Source 选择 GitHub Actions（或 Deploy from a branch → main / root）。" -ForegroundColor Green

# 把本工程包装成剪映草稿，注册到本机剪映的草稿库，然后打开剪映。
# 由「Stitchflow」导出的工程包自带本脚本；直接双击同目录的 install.cmd 即可。
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$source = Join-Path $here 'draft'

function Pause-Exit([int]$code) {
    Write-Host ''
    Read-Host '按回车键关闭'
    exit $code
}

Write-Host '=== 导出到剪映：安装草稿 ===' -ForegroundColor Cyan

if (-not (Test-Path $source)) {
    Write-Host "工程包不完整：找不到 $source" -ForegroundColor Red
    Pause-Exit 1
}

$draftRoot = Join-Path $env:LOCALAPPDATA 'JianyingPro\User Data\Projects\com.lveditor.draft'
if (-not (Test-Path $draftRoot)) {
    Write-Host "未找到剪映草稿目录，请先安装并打开一次剪映专业版：" -ForegroundColor Red
    Write-Host "  $draftRoot"
    Pause-Exit 1
}

$running = Get-Process -Name 'JianyingPro' -ErrorAction SilentlyContinue
if ($running) {
    Write-Host '检测到剪映正在运行。为避免草稿库被占用，请先完全退出剪映。' -ForegroundColor Yellow
    $answer = Read-Host '是否现在自动结束剪映进程？(Y/N)'
    if ($answer -match '^[Yy]') {
        Get-Process -Name 'JianyingPro', 'JianyingProTray' -ErrorAction SilentlyContinue | Stop-Process -Force
        Start-Sleep -Seconds 3
    } else {
        Write-Host '请手动退出剪映后重新运行本安装脚本。'
        Pause-Exit 2
    }
}

# 读取草稿名，冲突时加序号，绝不覆盖已有草稿
$nameFile = Join-Path $here 'draft_name.txt'
if (-not (Test-Path $nameFile)) { $nameFile = Join-Path $source 'draft_name.txt' }
$baseName = ''
if (Test-Path $nameFile) {
    $baseName = ([System.IO.File]::ReadAllText($nameFile, [System.Text.Encoding]::UTF8)).Trim()
}
if (-not $baseName) { $baseName = '成片工程' }
$name = $baseName
$n = 2
while (Test-Path (Join-Path $draftRoot $name)) {
    $name = "$baseName-$n"
    $n++
}

$target = Join-Path $draftRoot $name
Write-Host "目标草稿：$target"

# 复制草稿文件（不含草稿名占位文件）
New-Item -ItemType Directory -Path $target -Force | Out-Null
Get-ChildItem $source -Force | Where-Object { $_.Name -ne 'draft_name.txt' } |
    Copy-Item -Destination $target -Recurse -Force

# 生成新的草稿标识
$draftId = [Guid]::NewGuid().ToString().ToUpper()
$contentId = [Guid]::NewGuid().ToString().ToUpper()
$folderPosix = $target.Replace('\', '/')

function Write-Utf8NoBom([string]$path, [string]$text) {
    [System.IO.File]::WriteAllText($path, $text, (New-Object System.Text.UTF8Encoding($false)))
}

# 关键：剪映只识别绝对路径，这里把占位符换成本机的真实绝对路径
foreach ($file in 'draft_content.json', 'draft_meta_info.json') {
    $path = Join-Path $target $file
    if (-not (Test-Path $path)) { continue }
    $text = [System.IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8)
    $text = $text.Replace('__DRAFT_FOLDER__', $folderPosix)
    $text = $text.Replace('__DRAFT_ROOT__', $draftRoot.Replace('\', '/'))
    $text = $text.Replace('__DRAFT_NAME__', $name)
    $text = $text.Replace('__DRAFT_ID__', $draftId)
    $text = $text.Replace('__CONTENT_ID__', $contentId)
    Write-Utf8NoBom $path $text
}

# 注册到剪映草稿索引，否则首页不会显示。
# 索引可能不存在：剪映刚装好、从未打开过首页时就没有这个文件。
$indexPath = Join-Path $draftRoot 'root_meta_info.json'
$entries = @()
if (Test-Path $indexPath) {
    Copy-Item $indexPath ($indexPath + '.before-import-' + (Get-Date -Format 'yyyyMMdd-HHmmss')) -Force
    $raw = [System.IO.File]::ReadAllText($indexPath, [System.Text.Encoding]::UTF8)
    if ($raw -and $raw.Trim()) {
        try {
            $index = $raw | ConvertFrom-Json
            if ($index -and $index.all_draft_store) {
                $entries = @($index.all_draft_store | Where-Object { $_ -and $_.draft_name -ne $name })
            }
        } catch {
            Write-Host "索引文件无法解析，将重建：$($_.Exception.Message)" -ForegroundColor Yellow
            $entries = @()
        }
    }
} else {
    Write-Host '剪映草稿索引不存在，正在创建。' -ForegroundColor Cyan
}

$coverPath = Join-Path $target 'draft_cover.jpg'
$nowSeconds = [int]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
$nowMicros = $nowSeconds * 1000000

$entry = [pscustomobject]@{
    cloud_draft_cover                   = $false
    cloud_draft_sync                    = $false
    draft_cloud_last_action_download    = $false
    draft_cloud_purchase_info           = ''
    draft_cloud_template_id             = ''
    draft_cloud_tutorial_info           = ''
    draft_cloud_videocut_purchase_info  = ''
    draft_cover                         = $(if (Test-Path $coverPath) { $coverPath.Replace('\', '/') } else { '' })
    draft_fold_path                     = $folderPosix
    draft_id                            = $draftId
    draft_is_ai_shorts                  = $false
    draft_is_cloud_temp_draft           = $false
    draft_is_infinite_canvas_draft      = $false
    draft_is_invisible                  = $false
    draft_is_pippit_draft               = $false
    draft_is_web_article_video          = $false
    draft_json_file                     = ($folderPosix + '/draft_content.json')
    draft_name                          = $name
    draft_new_version                   = '110.0.0'
    draft_root_path                     = $draftRoot.Replace('\', '/')
    draft_timeline_materials_size       = 0
    draft_type                          = ''
    draft_web_article_video_enter_from  = ''
    pippit_avatar_url                   = ''
    pippit_extra_info                   = ''
    pippit_id                           = ''
    pippit_user_name                    = ''
    streaming_edit_draft_ready          = $true
    tm_draft_cloud_completed            = ''
    tm_draft_cloud_entry_id             = -1
    tm_draft_cloud_modified             = 0
    tm_draft_cloud_parent_entry_id      = -1
    tm_draft_cloud_space_id             = -1
    tm_draft_cloud_user_id              = -1
    tm_draft_create                     = $nowSeconds
    tm_draft_modified                   = $nowMicros
    tm_draft_removed                    = 0
    tm_duration                         = [int64]$index.tm_duration
}

$entries = @($entries) + $entry
if (-not $index) { $index = [pscustomobject]@{} }
$index | Add-Member -NotePropertyName all_draft_store -NotePropertyValue $entries -Force
$index | Add-Member -NotePropertyName draft_ids -NotePropertyValue $entries.Count -Force
$index | Add-Member -NotePropertyName root_path -NotePropertyValue $draftRoot.Replace('\', '/') -Force
Write-Utf8NoBom $indexPath ($index | ConvertTo-Json -Depth 20 -Compress)

Write-Host "草稿已安装：$name" -ForegroundColor Green

# 打开剪映
$exe = Join-Path $env:LOCALAPPDATA 'JianyingPro\Apps\JianyingPro.exe'
if (-not (Test-Path $exe)) {
    $found = Get-ChildItem (Join-Path $env:LOCALAPPDATA 'JianyingPro\Apps') -Filter 'JianyingPro.exe' -Recurse -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($found) { $exe = $found.FullName }
}
if (Test-Path $exe) {
    Start-Process $exe
    Write-Host '剪映已启动，在首页「本地草稿」里双击该草稿即可继续编辑。' -ForegroundColor Green
} else {
    Write-Host '未找到剪映程序，请手动打开剪映，草稿已在本地草稿列表中。' -ForegroundColor Yellow
}

Pause-Exit 0

# 本机剪映助手（Jianying Bridge）
# 作用：让局域网里的「Stitchflow」把成片工程直接装进这台电脑的剪映并打开。
# 只监听 127.0.0.1（本机回环），不对局域网开放。
param(
    [int]$Port = 8799,
    [switch]$Quiet,                 # 不向控制台输出
    [string]$LogFile = '',          # 写入日志文件，配合无窗口运行
    [switch]$Foreground             # 前台运行（默认无窗口时也保持轮询）
)

$ErrorActionPreference = 'Stop'
# 控制台按 UTF-8 输出，否则中文在 GBK 代码页下会乱码
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch { }
$Version = '1.1'

if (-not $LogFile) {
    try {
        $dir = Join-Path $env:LOCALAPPDATA 'JianyingAgent\logs'
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        $LogFile = Join-Path $dir ('agent-{0}.log' -f (Get-Date -Format 'yyyyMMdd'))
        # 只保留最近 7 天
        Get-ChildItem $dir -Filter 'agent-*.log' -ErrorAction SilentlyContinue |
            Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-7) } |
            Remove-Item -Force -ErrorAction SilentlyContinue
    } catch { }
}

function Say([string]$text, [string]$color = 'Gray') {
    $line = '[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $text
    if ($LogFile) {
        try { Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8 -ErrorAction SilentlyContinue } catch { }
    }
    if (-not $Quiet) { Write-Host $text -ForegroundColor $color }
}

function Find-DraftRoot {
    $root = Join-Path $env:LOCALAPPDATA 'JianyingPro\User Data\Projects\com.lveditor.draft'
    if (Test-Path $root) { return $root }
    return $null
}

function Find-JianyingExe {
    $base = Join-Path $env:LOCALAPPDATA 'JianyingPro\Apps'
    $direct = Join-Path $base 'JianyingPro.exe'
    if (Test-Path $direct) { return $direct }
    if (Test-Path $base) {
        $found = Get-ChildItem $base -Filter 'JianyingPro.exe' -Recurse -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($found) { return $found.FullName }
    }
    return $null
}

function Close-Jianying {
    $procs = Get-Process -Name 'JianyingPro', 'JianyingProTray' -ErrorAction SilentlyContinue
    if ($procs) {
        Say '正在关闭剪映，以便写入草稿库…' 'Yellow'
        $procs | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 3
    }
}

function Install-Package([string]$zipPath, [string]$preferredName) {
    $root = Find-DraftRoot
    if (-not $root) { throw '未找到剪映草稿目录，请先安装并打开一次剪映专业版' }

    $work = Join-Path $env:TEMP ('jybridge-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
    New-Item -ItemType Directory -Path $work -Force | Out-Null
    try {
        Expand-Archive -Path $zipPath -DestinationPath $work -Force
        $draftSource = Join-Path $work 'draft'
        if (-not (Test-Path $draftSource)) { throw '工程包不完整：缺少 draft 目录' }

        $nameFile = Join-Path $work 'draft_name.txt'
        $baseName = $preferredName
        if (-not $baseName -and (Test-Path $nameFile)) {
            $baseName = ([System.IO.File]::ReadAllText($nameFile, [System.Text.Encoding]::UTF8)).Trim()
        }
        if (-not $baseName) { $baseName = '成片工程' }
        $baseName = ($baseName -replace '[\\/:*?"<>|]', '-').Trim(' .')
        if (-not $baseName) { $baseName = '成片工程' }

        $name = $baseName
        $n = 2
        while (Test-Path (Join-Path $root $name)) {
            $name = "$baseName-$n"
            $n++
        }

        $target = Join-Path $root $name
        New-Item -ItemType Directory -Path $target -Force | Out-Null
        Get-ChildItem $draftSource -Force | Where-Object { $_.Name -ne 'draft_name.txt' } |
            Copy-Item -Destination $target -Recurse -Force

        # 剪映只认绝对路径：把占位符换成本机真实路径
        $draftId = [Guid]::NewGuid().ToString().ToUpper()
        $contentId = [Guid]::NewGuid().ToString().ToUpper()
        $folderPosix = $target.Replace('\', '/')
        $rootPosix = $root.Replace('\', '/')

        foreach ($file in 'draft_content.json', 'draft_meta_info.json') {
            $path = Join-Path $target $file
            if (-not (Test-Path $path)) { continue }
            $text = [System.IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8)
            $text = $text.Replace('__DRAFT_FOLDER__', $folderPosix)
            $text = $text.Replace('__DRAFT_ROOT__', $rootPosix)
            $text = $text.Replace('__DRAFT_NAME__', $name)
            $text = $text.Replace('__DRAFT_ID__', $draftId)
            $text = $text.Replace('__CONTENT_ID__', $contentId)
            [System.IO.File]::WriteAllText($path, $text, (New-Object System.Text.UTF8Encoding($false)))
        }

        # 注册进剪映草稿索引。索引文件可能不存在（剪映装好后从未打开过首页），
        # 此时新建一个而不是读取失败。
        $indexPath = Join-Path $root 'root_meta_info.json'
        $entries = @()
        if (Test-Path $indexPath) {
            $raw = [System.IO.File]::ReadAllText($indexPath, [System.Text.Encoding]::UTF8)
            if ($raw -and $raw.Trim()) {
                try {
                    $index = $raw | ConvertFrom-Json
                    if ($index -and $index.all_draft_store) {
                        $entries = @($index.all_draft_store | Where-Object { $_ -and $_.draft_name -ne $name })
                    }
                } catch {
                    Say "索引文件无法解析，将重建：$($_.Exception.Message)" 'Yellow'
                    Copy-Item $indexPath ($indexPath + '.broken-' + (Get-Date -Format 'yyyyMMddHHmmss')) -Force -ErrorAction SilentlyContinue
                    $entries = @()
                }
            }
        } else {
            Say '剪映草稿索引不存在，正在创建' 'Cyan'
        }

        $coverPath = Join-Path $target 'draft_cover.jpg'
        $nowSeconds = [int]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
        $duration = 0
        $metaPath = Join-Path $target 'draft_meta_info.json'
        if (Test-Path $metaPath) {
            $meta = [System.IO.File]::ReadAllText($metaPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
            $duration = [int64]$meta.tm_duration
        }

        $entry = [pscustomobject]@{
            cloud_draft_cover                  = $false
            cloud_draft_sync                   = $false
            draft_cloud_last_action_download   = $false
            draft_cloud_purchase_info          = ''
            draft_cloud_template_id            = ''
            draft_cloud_tutorial_info          = ''
            draft_cloud_videocut_purchase_info = ''
            draft_cover                        = $(if (Test-Path $coverPath) { $coverPath.Replace('\', '/') } else { '' })
            draft_fold_path                    = $folderPosix
            draft_id                           = $draftId
            draft_is_ai_shorts                 = $false
            draft_is_cloud_temp_draft          = $false
            draft_is_infinite_canvas_draft     = $false
            draft_is_invisible                 = $false
            draft_is_pippit_draft              = $false
            draft_is_web_article_video         = $false
            draft_json_file                    = ($folderPosix + '/draft_content.json')
            draft_name                         = $name
            draft_new_version                  = '110.0.0'
            draft_root_path                    = $rootPosix
            draft_timeline_materials_size      = 0
            draft_type                         = ''
            draft_web_article_video_enter_from = ''
            pippit_avatar_url                  = ''
            pippit_extra_info                  = ''
            pippit_id                          = ''
            pippit_user_name                   = ''
            streaming_edit_draft_ready         = $true
            tm_draft_cloud_completed           = ''
            tm_draft_cloud_entry_id            = -1
            tm_draft_cloud_modified            = 0
            tm_draft_cloud_parent_entry_id     = -1
            tm_draft_cloud_space_id            = -1
            tm_draft_cloud_user_id             = -1
            tm_draft_create                    = $nowSeconds
            tm_draft_modified                  = ($nowSeconds * 1000000)
            tm_draft_removed                   = 0
            tm_duration                        = $duration
        }

        $entries = @($entries) + $entry
        if (-not $index) { $index = [pscustomobject]@{} }
        $index | Add-Member -NotePropertyName all_draft_store -NotePropertyValue $entries -Force
        $index | Add-Member -NotePropertyName draft_ids -NotePropertyValue $entries.Count -Force
        $index | Add-Member -NotePropertyName root_path -NotePropertyValue $rootPosix -Force
        [System.IO.File]::WriteAllText($indexPath, ($index | ConvertTo-Json -Depth 20 -Compress),
            (New-Object System.Text.UTF8Encoding($false)))

        return $name
    }
    finally {
        Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Read-RequestRaw($stream) {
    # 全程按字节读取：StreamReader 会预读缓冲，把 body 吞掉后再读 socket 就会挂起。
    $buffer = New-Object System.Collections.Generic.List[byte]
    $one = New-Object byte[] 1
    $headerEnd = -1
    while ($headerEnd -lt 0) {
        $n = $stream.Read($one, 0, 1)
        if ($n -le 0) { return $null }
        $buffer.Add($one[0])
        $count = $buffer.Count
        if ($count -ge 4 -and $buffer[$count-1] -eq 10 -and $buffer[$count-2] -eq 13 -and
            $buffer[$count-3] -eq 10 -and $buffer[$count-4] -eq 13) {
            $headerEnd = $count
        }
    }
    $headerText = [System.Text.Encoding]::UTF8.GetString($buffer.GetRange(0, $headerEnd).ToArray())
    $lines = $headerText -split "`r`n"
    $requestLine = $lines[0]
    $parts = $requestLine.Split(' ')
    if ($parts.Count -lt 2) { return $null }

    $headers = @{}
    for ($i = 1; $i -lt $lines.Count; $i++) {
        $line = $lines[$i]
        if (-not $line) { continue }
        $idx = $line.IndexOf(':')
        if ($idx -gt 0) {
            $headers[$line.Substring(0, $idx).Trim().ToLower()] = $line.Substring($idx + 1).Trim()
        }
    }

    $length = 0
    if ($headers.ContainsKey('content-length')) {
        [void][int]::TryParse($headers['content-length'], [ref]$length)
    }
    $bodyBytes = New-Object byte[] $length
    $read = 0
    while ($read -lt $length) {
        $n = $stream.Read($bodyBytes, $read, $length - $read)
        if ($n -le 0) { break }
        $read += $n
    }
    $bodyText = ''
    if ($read -gt 0) { $bodyText = [System.Text.Encoding]::UTF8.GetString($bodyBytes, 0, $read) }

    return @{ method = $parts[0].ToUpper(); path = $parts[1]; headers = $headers; body = $bodyText }
}

function Write-Response($stream, [int]$status, [string]$contentType, [byte[]]$body) {
    $reasons = @{ 200 = 'OK'; 204 = 'No Content'; 400 = 'Bad Request'; 404 = 'Not Found'; 500 = 'Internal Server Error' }
    $reason = $reasons[$status]
    if (-not $reason) { $reason = 'OK' }
    $head = "HTTP/1.1 $status $reason`r`n" +
            "Content-Type: $contentType`r`n" +
            "Content-Length: $($body.Length)`r`n" +
            "Access-Control-Allow-Origin: *`r`n" +
            "Access-Control-Allow-Methods: GET, POST, OPTIONS`r`n" +
            "Access-Control-Allow-Headers: Content-Type`r`n" +
            "Access-Control-Allow-Private-Network: true`r`n" +
            "Access-Control-Max-Age: 600`r`n" +
            "Connection: close`r`n`r`n"
    $headBytes = [System.Text.Encoding]::ASCII.GetBytes($head)
    $stream.Write($headBytes, 0, $headBytes.Length)
    if ($body.Length -gt 0) { $stream.Write($body, 0, $body.Length) }
    $stream.Flush()
}

function Send-Json($stream, [int]$status, $payload) {
    $json = $payload | ConvertTo-Json -Depth 8 -Compress
    Write-Response $stream $status 'application/json; charset=utf-8' ([System.Text.Encoding]::UTF8.GetBytes($json))
}

function Handle-Request($stream) {
    $request = Read-RequestRaw $stream
    if (-not $request) { return }
    $path = ($request.path -split '\?')[0].TrimEnd('/')

    if ($request.method -eq 'OPTIONS') {
        Write-Response $stream 204 'text/plain' ([byte[]]@())
        return
    }

    if ($path -eq '/health' -or $path -eq '') {
        Send-Json $stream 200 @{
            ok         = $true
            agent      = 'jianying-bridge'
            version    = $Version
            machine    = $env:COMPUTERNAME
            jianying   = [bool](Find-JianyingExe)
            draft_root = [bool](Find-DraftRoot)
        }
        return
    }

    if ($path -eq '/import' -and $request.method -eq 'POST') {
        $bodyText = $request.body
        if (-not $bodyText) { Send-Json $stream 400 @{ ok = $false; error = '请求体为空' }; return }
        $body = $bodyText | ConvertFrom-Json
        $url = $body.url
        if (-not $url) { Send-Json $stream 400 @{ ok = $false; error = '缺少工程包地址' }; return }
        if (-not (Find-DraftRoot)) { Send-Json $stream 400 @{ ok = $false; error = '本机未安装剪映专业版' }; return }

        $tempZip = Join-Path $env:TEMP ('jybridge-' + [Guid]::NewGuid().ToString('N').Substring(0, 8) + '.zip')
        try {
            Say "下载工程包：$url" 'Cyan'
            $ProgressPreference = 'SilentlyContinue'
            Invoke-WebRequest -Uri $url -OutFile $tempZip -UseBasicParsing -TimeoutSec 1800
            $size = (Get-Item $tempZip).Length
            Say ("已下载 {0:N1} MB" -f ($size / 1MB)) 'Cyan'

            Close-Jianying
            $name = Install-Package -zipPath $tempZip -preferredName $body.name
            Say "草稿已安装：$name" 'Green'

            $exe = Find-JianyingExe
            if ($exe) {
                Start-Process $exe
                Say '剪映已启动' 'Green'
            }
            Send-Json $stream 200 @{
                ok         = $true
                draft_name = $name
                size       = $size
                launched   = [bool]$exe
                machine    = $env:COMPUTERNAME
            }
        }
        catch {
            Say "导入失败：$($_.Exception.Message)" 'Red'
            Send-Json $stream 500 @{ ok = $false; error = $_.Exception.Message }
        }
        finally {
            Remove-Item $tempZip -Force -ErrorAction SilentlyContinue
        }
        return
    }

    Send-Json $stream 404 @{ ok = $false; error = '未知接口' }
}

# ---- 启动 ----
if (-not (Find-DraftRoot)) {
    Say '警告：未找到剪映草稿目录，请先安装并打开一次剪映专业版。' 'Yellow'
}

# 单实例保护：端口已被占用说明助手已在运行，本次直接退出。
$already = $false
try {
    $probe = New-Object System.Net.Sockets.TcpClient
    $probe.Connect('127.0.0.1', $Port)
    $already = $probe.Connected
    $probe.Close()
} catch { }
if ($already) {
    Say "端口 $Port 已有助手在运行，本次退出。" 'Yellow'
    exit 0
}

$listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $Port)
try {
    $listener.Start()
}
catch {
    Say "无法监听端口 $Port：$($_.Exception.Message)" 'Red'
    Say '可能已有助手在运行，或端口被占用。' 'Yellow'
    if (-not $Quiet) { Read-Host '按回车键关闭' }
    exit 1
}

Say '=== 剪映助手已启动 ===' 'Green'
Say "监听：http://127.0.0.1:$Port/  (仅本机可访问)"
Say "版本：$Version   机器：$env:COMPUTERNAME"
if (-not $Quiet) { Say '保持此窗口开启；关闭窗口即停止助手。' }
Say ''

while ($true) {
    $client = $null
    try {
        $client = $listener.AcceptTcpClient()
        $client.ReceiveTimeout = 30000
        Handle-Request $client.GetStream()
    }
    catch {
        Say "请求处理失败：$($_.Exception.Message)" 'Red'
    }
    finally {
        if ($client) { $client.Close() }
    }
}

# SPDX-License-Identifier: Apache-2.0
# 시안 페이지 버튼(cursor-playground:// 주소)을 받아 커서 구성표를 적용하거나 되돌린다.
# setup.ps1 이 이 파일을 %LOCALAPPDATA%\cursor-playground 에 내려받고 -Setup 으로 실행한다.
#
# 받는 주소는 아래 여섯 가지뿐이다. 어느 웹 페이지든 이 주소를 부를 수 있으므로 그 밖의 요청은 전부 무시한다.
#   cursor-playground://apply/<구성표>/<방문>[/<크기>[/<색조>]]  커서를 내려받아 구성표로 등록하고 바로 적용 (구성표는 schemes.json 에 있는 것만)
#                                              <색조> 가 0 이 아니면 색상환을 그만큼 돌린 새 구성표(예: 네온 색조120)로 만든다
#                                              <동물>.<커서> 꼴이면 동물만 돌리고 화살표는 그 색으로 칠한다(냥이·댕댕이·짹짹이, 예: 색조30 커서120)
#                                              그 뒤에 /<모양>, 맨 끝에 /<점> 을 붙이면 고른 칸의 핫스팟에 파란 점을 찍는다
#                                              <점> 은 dot(링크 칸만) 이나 dot.<칸>.<칸>… (칸은 아래 $slots 의 파일 이름, 예: dot.arrow.hand)
#   cursor-playground://size/<크기>/<방문>      포인터 크기만 바꿈. <크기> 는 32, 48, 64, 96, 128 중 하나
#   cursor-playground://restore/<방문>          그 방문에서 처음 적용하기 직전 상태로 되돌림
#   cursor-playground://status                  지금 상태를 알림 창으로 보여 줌
#   cursor-playground://settings                마우스 속성 창을 포인터 탭으로 엶
#   cursor-playground://schedule/<방문>/<시>-<구성표>-<색조>[-<모양>][-<점>]/...  정한 시각마다 그 구성표로 바꾸는 작업을 등록 (최대 6칸)
#   cursor-playground://unschedule              등록한 자동 전환 작업을 지움
#   cursor-playground://unlink                  설치할 때 상태로 되돌린 뒤 주소 연결과 설치 폴더까지 지움
# <방문> 은 페이지를 열 때마다 새로 만드는 16자리 번호. 같은 방문 안에서 여러 번 적용해도 백업은 처음 한 번만 뜬다.
#
# 이 파일은 한글 때문에 UTF-8 BOM 으로 저장해야 한다 (Windows PowerShell 5.1 은 BOM 이 없으면 ANSI 로 읽음).
[CmdletBinding(PositionalBinding = $false)]
param([string]$Url, [switch]$Setup, [string]$Apply, [string]$Hue, [string]$Shape, [switch]$Dot, [string]$DotSlots)  # -Apply 는 자동 전환 작업이 부른다
# -Dot 은 링크 칸만 점(예전에 등록한 작업도 이 꼴), -DotSlots arrow.hand 는 고른 칸마다 점
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # 내려받기 진행 표시가 꽤 느리게 만든다

$base = 'https://ruminem.github.io/cursor-playground/win-cursor'
if ($env:CURSOR_PLAYGROUND_BASE) { $base = $env:CURSOR_PLAYGROUND_BASE }  # 로컬 시험용

$prefix = 'cursor-playground '
$root = Join-Path $env:LOCALAPPDATA 'cursor-playground'
$initialFile = Join-Path $root 'backup-initial.json'  # 설치할 때 상태. 완전 제거 때 돌아감
$visitFile = Join-Path $root 'backup-visit.json'      # 마지막 방문에서 처음 적용하기 직전 상태. 원래대로 때 돌아감
$cursorsKey = 'HKCU:\Control Panel\Cursors'
$schemesKey = 'HKCU:\Control Panel\Cursors\Schemes'
$linkKey = 'HKCU:\Software\Classes\cursor-playground'
$accessKey = 'HKCU:\Software\Microsoft\Accessibility'  # 설정 앱의 포인터 크기 슬라이더(1~15)가 읽는 곳

# 구성표 17칸 순서와 칸마다 받을 파일 이름. 움직이는 구성표는 .ani, 나머지는 .cur
$slots = [ordered]@{
    Arrow = 'arrow'; Help = 'help'; AppStarting = 'busy'; Wait = 'wait'; Crosshair = 'cross'; IBeam = 'ibeam'
    NWPen = 'pen'; No = 'no'; SizeNS = 'ns'; SizeWE = 'we'; SizeNWSE = 'nwse'; SizeNESW = 'nesw'; SizeAll = 'move'
    UpArrow = 'up'; Hand = 'hand'; Pin = 'pin'; Person = 'person'
}
# 클릭 점 토큰(dot · dot.arrow.hand)을 점 찍을 칸 파일 이름 목록으로. 칸 차례는 위 표 차례로 맞추고
# 모르는 칸이 하나라도 있으면 $null (주소를 통째로 무시). dot 하나는 예전 주소 그대로 링크 칸만
function Get-DotFiles([string]$token) {
    if (-not $token) { return , @() }
    if ($token -ceq 'dot') { return , @('hand') }
    $want = @($token -split '\.' | Select-Object -Skip 1)
    if (-not $want.Count -or ($want | Where-Object { $slots.Values -cnotcontains $_ })) { return $null }
    , @($slots.Values | Where-Object { $want -ccontains $_ })
}
# 점 칸 목록을 다시 토큰으로 (폴더 이름·작업 인자에 쓴다). 링크 칸만이면 예전처럼 dot
function Get-DotToken($files) {
    if (-not $files -or -not $files.Count) { '' }
    elseif ($files.Count -eq 1 -and $files[0] -ceq 'hand') { 'dot' }
    else { 'dot.' + ($files -join '.') }
}
# 받는 주소 두 가지. test_dot.ps1 이 이 둘을 그대로 가져다 검사한다
$dotPattern = '(dot(?:\.[a-z]{2,6}){0,17})'
$applyPattern = '^cursor-playground://apply/([a-z]{1,20})/([a-z0-9]{16})(?:/(32|48|64|96|128)(?:/((?:m[0-9]{1,3}\.[0-9]{1,3}|[0-9]{1,3}(?:\.[0-9]{1,3})?))(?:/(?!dot(?:[./]|$))([a-z]{1,12}))?(?:/' + $dotPattern + ')?)?)?/?$'
$schedulePattern = '^cursor-playground://schedule/([a-z0-9]{16})((?:/[0-9]{1,2}-[a-z]{1,20}-(?:m[0-9]{1,3}\.[0-9]{1,3}|[0-9]{1,3}(?:\.[0-9]{1,3})?)(?:-(?!dot(?:\.|-|/|$))[a-z]{1,12})?(?:-dot(?:\.[a-z]{2,6}){0,17})?){1,6})/?$'

# ── 내려받기 ────────────────────────────────────────────────────────────
# 칸 17개를 Invoke-WebRequest 로 하나씩 받으면 왕복이 17번 줄을 선다. HttpClient 로 한꺼번에 걸어 두고 모아 받는다
# (2026-10-05 윈도우 러너 첫 판 1.7초 → 0.7초). .NET Framework 는 호스트당 연결이 기본 2개라 올려 둔다
function Get-Http {
    if (-not $script:http) {
        Add-Type -AssemblyName System.Net.Http
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        [Net.ServicePointManager]::DefaultConnectionLimit = 32
        $script:http = New-Object Net.Http.HttpClient
    }
    $script:http
}

# 받기를 걸기만 하고 기다리지 않는다. 결과는 Receive-Bytes 로 꺼낸다
function Start-Get($uri) { (Get-Http).GetAsync($uri) }

# 끝날 때까지 기다려 바이트를 돌려준다. 404 면 $null(모양 쪽에 없는 칸), 그 밖의 실패는 던진다
function Receive-Bytes($task, $uri) {
    try { $response = $task.GetAwaiter().GetResult() }
    catch { throw "받기 실패 $uri`n$($_.Exception.GetBaseException().Message)" }
    if ([int]$response.StatusCode -eq 404) { return $null }
    if (-not $response.IsSuccessStatusCode) { throw "받기 실패 $uri (HTTP $([int]$response.StatusCode))" }
    , $response.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()   # 쉼표가 없으면 바이트가 하나씩 풀려 나간다
}


# CTM1 자료는 선언한 바이트 수 및 SHA로 묶는다. 큰 응답을 메모리에 무제한으로 읽지 않는다.
function Start-BoundedGet($uri) { (Get-Http).GetAsync($uri, [Net.Http.HttpCompletionOption]::ResponseHeadersRead) }
function Receive-BoundedBytes($task, $uri, [int]$limit, [int]$exact = -1) {
    $response = $null
    try {
        $response = $task.GetAwaiter().GetResult()
        if (-not $response.IsSuccessStatusCode) { throw "받기 실패 $uri (HTTP $([int]$response.StatusCode))" }
        $length = $response.Content.Headers.ContentLength
        if ($null -ne $length -and ($length -gt $limit -or ($exact -ge 0 -and $length -ne $exact))) { throw "CTM1 응답 크기 오류 $uri" }
        $input = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
        $out = New-Object IO.MemoryStream
        try {
            [byte[]]$buffer = New-Object byte[] 16384
            while (($n = $input.Read($buffer, 0, $buffer.Length)) -gt 0) {
                if ($out.Length + $n -gt $limit) { throw "CTM1 응답 크기 제한 초과 $uri" }
                $out.Write($buffer, 0, $n)
            }
            if ($exact -ge 0 -and $out.Length -ne $exact) { throw "CTM1 응답 크기 불일치 $uri" }
            ,$out.ToArray()
        } finally { $input.Dispose(); $out.Dispose() }
    } finally { if ($response) { $response.Dispose() } }
}
function Get-CatTintManifest {
    $uri = "$base/cat-tint/manifest.json"
    [byte[]]$bytes = Receive-BoundedBytes (Start-BoundedGet $uri) $uri 1048576
    $manifest = [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
    if ($manifest.version -ne 1 -or -not $manifest.schemes) { throw 'CTM1 목록 버전 오류' }
    $manifest
}

# Pages 의 목록(schemes.json·shapes.json)은 한 번만 받는다. 주소를 풀자마자 Request-List 로 둘 다 걸어 두면 같이 받는다
function Request-List($file) {
    if (-not $script:lists) { $script:lists = @{} }
    if (-not $script:lists.ContainsKey($file)) { $script:lists[$file] = Start-Get "$base/$file" }
}
function Get-List($file) {
    Request-List $file
    if ($script:lists[$file] -is [Threading.Tasks.Task]) {
        $bytes = Receive-Bytes $script:lists[$file] "$base/$file"
        if ($null -eq $bytes) { throw "받기 실패 $base/$file (HTTP 404)" }
        # PowerShell 5.1 의 ConvertFrom-Json 은 배열을 한 덩어리로 넘기므로 ForEach-Object 로 푼다
        $script:lists[$file] = @([Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json | ForEach-Object { $_ })
    }
    $script:lists[$file]
}

# 구성표 목록은 Pages 의 schemes.json 에서 읽는다. 테마가 늘어도 이 스크립트를 다시 설치할 필요가 없음
function Get-Scheme($id) {
    $entry = Get-List 'schemes.json' | Where-Object { $_.id -ceq $id } | Select-Object -First 1
    # 레지스트리 이름에 들어가므로 글자·숫자·공백만 허용
    if ($entry -and $entry.name -match '^[\p{L}\p{N} ]{1,20}$') { $entry }
}

# 냥이는 정확한 CTM1 마스크가 필요한 별도 m<동물>.<커서> 토큰만 사용한다.
# 예전 숫자 토큰은 원본 유지(옛 설치본의 색 분리 비트 사용을 피한다).
function Test-CatScheme($scheme) {
    return ($scheme -and $scheme.category -ceq '냥이 · 애니')
}
function Get-SchemeHue($scheme, [string]$token) {
    $hue = Get-HueToken $token
    if ($null -eq $hue) { return $null }
    if (Test-CatScheme $scheme) {
        # 냥이 원화/동물 색은 고정한다. 구형 m 토큰에 동물 값이
        # 남아 있어도 커서 값만 사용하며 0 이면 원본을 적용한다.
        if ($token -cmatch '^m' -and $hue) {
            $to = [int](($hue -split '\.')[1])
            if ($to) { return "m0.$to" }
        }
        return ''
    }
    if ($token -cmatch '^m') { return $null }
    return $hue
}

# 커서 모양 목록도 Pages 에서 읽는다. 첫 번째가 기본 모양이고, 그때는 dist/<구성표>/ 를 그대로 쓴다
function Get-Shape($id, $scheme) {
    if (Test-CatScheme $scheme) { return }
    if ($id -cnotmatch '^[a-z]{1,12}$') { return }
    foreach ($option in $scheme.extra_shapes) {
        if ($option.id -ceq $id -and $option.category -ceq $scheme.category -and $option.name -match '^[\p{L}\p{N} ]{1,20}$') { return $option }
    }
    $shapes = @(Get-List 'shapes.json')
    $entry = $shapes | Where-Object { $_.id -ceq $id } | Select-Object -First 1
    # 기본 모양은 따로 받을 것이 없어 아무것도 돌려주지 않는다. 이름은 레지스트리에 들어가므로 글자·숫자·공백만
    if ($entry -and $entry.id -cne $shapes[0].id -and $entry.name -match '^[\p{L}\p{N} ]{1,20}$') { $entry }
}

# 색조 토큰 다듬기: "120" 은 전부 돌리기, "30.120" 은 동물 30° 돌리고 화살표 120° 칠하기(시안 페이지 hueOf).
# 다 0 이면 '' (원래 색), 모르는 꼴이면 $null. "30.0" 은 화살표를 그대로 두라는 뜻이라 "30" 으로 줄이지 않는다
function Get-HueToken([string]$token) {
    if (-not $token) { return '' }
    if ($token -cmatch '^m([0-9]{1,3})\.([0-9]{1,3})$') {
        $deg = [int]$Matches[1]; $to = [int]$Matches[2]
        if ($deg -gt 359 -or $to -gt 359) { return $null }
        if (-not $deg -and -not $to) { return '' }
        return "m$deg.$to"
    }
    if ($token -cnotmatch '^([0-9]{1,3})(?:\.([0-9]{1,3}))?$') { return $null }
    $deg = [int]$Matches[1]; $to = [int]('0' + $Matches[2])
    if ($deg -gt 359 -or $to -gt 359) { return $null }
    if (-not $deg -and -not $to) { return '' }
    if ($null -ne $Matches[2]) { "$deg.$to" } else { "$deg" }
}

# 레지스트리에 들어갈 구성표 이름: 테마 + 모양 + 색조 + 점
function Get-SchemeName($entry, [string]$hue, $shape, $dots) {
    $name = $entry.name
    if ($shape) { $name = "$name $($shape.name)" }
    $t = @("$hue".TrimStart('m') -split '\.')
    if ([int]('0' + $t[0])) { $name = "$name 색조$($t[0])" }
    if ($t.Count -gt 1 -and [int]$t[1]) { $name = "$name 커서$($t[1])" }
    # 링크 칸만이면 예전 이름 그대로 '점', 칸을 여럿 고르면 그 수를 붙인다
    if ($dots -and $dots.Count) { $name = if ((Get-DotToken $dots) -ceq 'dot') { "$name 점" } else { "$name 점$($dots.Count)" } }
    $name
}

# 주소 형식이 늘어나면 예전에 설치한 이 파일은 새 주소를 못 알아본다. 그때 새 파일을 받아
# 갈아 끼우고 같은 주소로 한 번만 다시 부른다 (설치할 때와 같은 곳에서 받는다)
function Update-Self($url) {
    if ($env:CURSOR_PLAYGROUND_RETRY) { return $false }   # 새 파일도 모르는 주소면 한 번으로 끝낸다
    $new = Join-Path $root 'handler.new.ps1'
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri "$base/handler.ps1" -OutFile $new
        $text = [Text.Encoding]::UTF8.GetString([IO.File]::ReadAllBytes($new))
        $same = (Get-FileHash $new).Hash -eq (Get-FileHash $PSCommandPath).Hash
        if ($same -or $text -notmatch 'cursor-playground://apply/') { Remove-Item $new -Force; return $false }
        Move-Item $new $PSCommandPath -Force
        $env:CURSOR_PLAYGROUND_RETRY = '1'
        # 새 파일이 찍는 글은 콘솔로 보낸다. 그냥 두면 이 함수의 반환값에 섞인다
        & "$PSHOME\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath -Url $url |
            ForEach-Object { Write-Host $_ }
        return $true
    } catch {
        if (Test-Path $new) { Remove-Item $new -Force }
        return $false
    }
}

function Notify($text, [switch]$IsError) {
    if ($env:CURSOR_PLAYGROUND_NO_POPUP) { if ($IsError) { "오류: $text" } else { $text }; return }
    Add-Type -AssemblyName System.Windows.Forms
    $icon = if ($IsError) { 'Error' } else { 'Information' }
    [void][Windows.Forms.MessageBox]::Show($text, 'cursor-playground', 'OK', $icon)
}

# 레지스트리를 바꾼 뒤 윈도우에 커서를 다시 읽으라고 알린다
function Update-Cursors {
    Initialize-CSharp
    # SPI_SETCURSORS, SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
    [void][CursorPlayground.Native]::SystemParametersInfo(0x57, 0, [IntPtr]::Zero, 0x03)
}

# 포인터 크기는 레지스트리만 바꾸면 반영되지 않는다. 설정 앱이 쓰는 문서화되지 않은 호출(0x2029)로 바꾸며,
# 이 호출이 CursorBaseSize 도 같이 저장한다
function Set-SystemCursorSize([int]$size) {
    [void](Update-Cursors)
    [void][CursorPlayground.Native]::SystemParametersInfo(0x2029, 0, [IntPtr]$size, 0x01)
}

# ── 백업 ────────────────────────────────────────────────────────────────
function Save-State($file, $visit) {
    $key = Get-Item $cursorsKey
    $values = foreach ($name in $key.GetValueNames()) {
        [pscustomobject]@{
            Name  = $name
            Kind  = $key.GetValueKind($name).ToString()
            Value = $key.GetValue($name, $null, 'DoNotExpandEnvironmentNames')
        }
    }
    New-Item -ItemType Directory -Force $root | Out-Null
    $access = (Get-ItemProperty $accessKey -ErrorAction SilentlyContinue).CursorSize
    ConvertTo-Json -Depth 3 ([pscustomobject]@{ Visit = $visit; Values = @($values); AccessCursorSize = $access }) | Set-Content -Path $file -Encoding UTF8
}

function Read-State($file) {
    if (-not (Test-Path $file)) { return $null }
    Get-Content $file -Raw -Encoding UTF8 | ConvertFrom-Json
}

function Restore-State($state) {
    # PowerShell 5.1 의 ConvertFrom-Json 은 배열을 한 덩어리로 넘기므로 ForEach-Object 로 풀어야 한다
    $saved = @($state.Values | ForEach-Object { $_ })
    $key = Get-Item $cursorsKey
    $keep = @($saved | ForEach-Object { $_.Name })
    foreach ($name in $key.GetValueNames()) {
        if ($name -ne '' -and $name -notin $keep) { Remove-ItemProperty -Path $cursorsKey -Name $name }
    }
    foreach ($v in $saved) {
        $name = if ($v.Name -eq '') { '(default)' } else { $v.Name }
        New-ItemProperty -Path $cursorsKey -Name $name -Value $v.Value -PropertyType $v.Kind -Force | Out-Null
    }
    $base = (Get-ItemProperty $cursorsKey).CursorBaseSize
    Set-SystemCursorSize $(if ($base) { $base } else { 32 })
    if ($state.PSObject.Properties['AccessCursorSize']) {
        if ($null -eq $state.AccessCursorSize) { Remove-ItemProperty -Path $accessKey -Name CursorSize -ErrorAction SilentlyContinue }
        else { New-ItemProperty -Path $accessKey -Name CursorSize -Value ([int]$state.AccessCursorSize) -PropertyType DWord -Force | Out-Null }
    }
    Update-Cursors
}

# ── C# ──────────────────────────────────────────────────────────────────
# 커서를 다시 읽으라는 알림(Native)과 색조·클릭 점(Recolor). 윈도우에 들어 있는 C# 컴파일러로 굽는다.
# 부를 때마다 컴파일하면 csc.exe 를 띄우느라 느려서(러너 첫 판 0.7초, PC 는 Defender 가 컴파일러를 검사해 더 걸릴 수 있음)
# 소스 해시를 이름에 넣은 dll 로 한 번만 굽고 다음부터는 불러오기만 한다. 이 파일을 고치면 해시가 바뀌어 저절로 다시 굽는다
function Initialize-CSharp {
    if ('CursorPlayground.Recolor' -as [type]) { return }
    $refs = @('System.dll', 'System.Drawing.dll')
    if (-not $script:inMemory) {
        try {
            $sha = [Security.Cryptography.SHA256]::Create()
            $hash = -join ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($csharp))[0..7] | ForEach-Object { $_.ToString('x2') })
            $dll = Join-Path $root "csharp-$hash.dll"
            if (-not (Test-Path $dll)) {
                # 따로 구운 뒤 옮긴다. 두 창이 같이 구우면 먼저 옮긴 쪽 것을 쓴다
                $work = Join-Path $root "csharp-$PID"
                New-Item -ItemType Directory -Force $work | Out-Null
                $options = New-Object CodeDom.Compiler.CompilerParameters
                $options.OutputAssembly = Join-Path $work "csharp-$hash.dll"
                $options.ReferencedAssemblies.AddRange($refs)
                $result = (New-Object Microsoft.CSharp.CSharpCodeProvider).CompileAssemblyFromSource($options, $csharp)
                if ($result.Errors.HasErrors) { throw ($result.Errors | Out-String) }
                try { Move-Item $options.OutputAssembly $dll -ErrorAction Stop } catch { if (-not (Test-Path $dll)) { throw } }
                Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
                # 옛 판 dll. 다른 창이 쥐고 있으면 못 지우고 다음 번에 지운다
                Get-ChildItem $root -Filter 'csharp-*.dll' | Where-Object { $_.FullName -ne $dll } | Remove-Item -Force -ErrorAction SilentlyContinue
            }
            Add-Type -Path $dll
            return
        } catch { }   # 굽기나 불러오기가 막히면(폴더 권한·정책) 아래에서 예전처럼 메모리에 컴파일한다
        if ('CursorPlayground.Recolor' -as [type]) { return }
    }
    Add-Type -ReferencedAssemblies System.Drawing -TypeDefinition $csharp
}

# 커서 파일 안 PNG 를 픽셀마다 다시 칠한다. PowerShell 반복문으로는 너무 느려서 C# 으로 짰다
$csharp = @'
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

namespace CursorPlayground {
    public static class Native {
        [DllImport("user32.dll")] public static extern bool SystemParametersInfo(uint action, uint param, IntPtr vparam, uint winini);
    }

    // 커서 파일 안 PNG 의 픽셀 색을 바꾼다. 식은 preview.tpl.html 의 rotate()·recolor() 와 같다.
    public static class Recolor {
        static double Hue2(double p, double q, double t) {
            if (t < 0) t += 1; if (t > 1) t -= 1;
            if (t < 1.0 / 6) return p + (q - p) * 6 * t;
            if (t < 0.5) return q;
            if (t < 2.0 / 3) return p + (q - p) * (2.0 / 3 - t) * 6;
            return p;
        }
        static byte ToByte(double v) {
            return (byte)Math.Max(0, Math.Min(255, Math.Floor(v * 255 + 0.5)));
        }
        // 칸 하나. to 가 0 이면 색상환을 deg 만큼 돌리고, 아니면 색상을 to 로 박는다(커서 색) — 무채색에 가까운 칸은
        // 채도를 주고 밝기를 0.2–0.8 로 눌러야 색이 보인다 (preview.tpl.html 의 spin() 과 같다)
        static void Spin(byte[] bgra, int i, int deg, int to) {
            double b = bgra[i] / 255.0, g = bgra[i + 1] / 255.0, r = bgra[i + 2] / 255.0;
            double max = Math.Max(r, Math.Max(g, b)), min = Math.Min(r, Math.Min(g, b));
            double l = (max + min) / 2, c = max - min, s = 0, h = 0;
            if (c == 0 && to == 0) return;
            if (c != 0) {
                s = l > 0.5 ? c / (2 - max - min) : c / (max + min);
                if (max == r) h = (g - b) / c + (g < b ? 6 : 0); else if (max == g) h = (b - r) / c + 2; else h = (r - g) / c + 4;
            }
            if (to != 0) { if (s < 0.2) { s = 0.75; l = 0.2 + 0.6 * l; } h = to / 360.0; }
            else { h = h / 6 + deg / 360.0; h -= Math.Floor(h); }
            double q = l < 0.5 ? l * (1 + s) : l + s - l * s, p = 2 * l - q;
            bgra[i + 2] = ToByte(Hue2(p, q, h + 1.0 / 3));
            bgra[i + 1] = ToByte(Hue2(p, q, h));
            bgra[i] = ToByte(Hue2(p, q, h - 1.0 / 3));
        }
        public static void Rotate(byte[] bgra, int deg) {
            for (int i = 0; i < bgra.Length; i += 4) if (bgra[i + 3] != 0) Spin(bgra, i, deg, 0);
        }
        // 동물(파랑 끝 비트 짝수)은 deg 만큼 돌리고 커서(홀수)는 to 색으로 칠한다. 반쯤 비치는 칸은 둘레 불투명 칸 중
        // 많은 쪽(한 칸 테 → 두 칸 테, 같으면 커서), 두 칸 안에 불투명 칸이 없으면 알파 끝 비트(홀수 커서).
        // preview.tpl.html 의 recolor() 와 같다
        public static void Split(byte[] bgra, int stride, int w, int ht, int deg, int to) {
            var kind = new byte[w * ht];
            for (int y = 0; y < ht; y++)
                for (int x = 0; x < w; x++) {
                    int i = y * stride + x * 4;
                    if (bgra[i + 3] == 255) kind[y * w + x] = (byte)((bgra[i] & 1) == 1 ? 1 : 2);
                }
            for (int y = 0; y < ht; y++)
                for (int x = 0; x < w; x++) {
                    int i = y * stride + x * 4;
                    if (bgra[i + 3] == 0) continue;
                    int k = kind[y * w + x];
                    for (int rr = 1; k == 0 && rr <= 2; rr++) {
                        int one = 0, two = 0;
                        for (int yy = Math.Max(0, y - rr); yy <= Math.Min(ht - 1, y + rr); yy++)
                            for (int xx = Math.Max(0, x - rr); xx <= Math.Min(w - 1, x + rr); xx++) {
                                int v = kind[yy * w + xx]; if (v == 1) one++; else if (v == 2) two++;
                            }
                        if (one + two > 0) k = one >= two ? 1 : 2;
                    }
                    if (k == 0) k = (bgra[i + 3] & 1) == 1 ? 1 : 2;   // 둘레에 불투명 칸이 없으면 알파 끝 비트
                    if (k == 1) { if (to != 0) Spin(bgra, i, 0, to); }
                    else if (deg != 0) Spin(bgra, i, deg, 0);
                }
        }
        // 색조 토큰(Get-HueToken): "" 그대로, "120" 전부 돌리기, "30.120" 동물만 돌리고 커서 칠하기
        static void Paint(byte[] bgra, int stride, int w, int ht, string hue) {
            if (string.IsNullOrEmpty(hue)) return;
            var t = hue.Split('.');
            if (t.Length == 1) { int deg = int.Parse(t[0]); if (deg != 0) Rotate(bgra, deg); }
            else Split(bgra, stride, w, ht, int.Parse(t[0]), int.Parse(t[1]));
        }
        // 링크 클릭 점: 핫스팟 칸에 파란 칸, 둘레에 흰 테. 굵기는 32px 마다 한 칸 (preview.tpl.html 의 mark() 와 같다)
        public static void Mark(byte[] bgra, int stride, int w, int h, int hx, int hy) {
            int k = Math.Max(1, (w + 16) / 32);
            for (int y = hy - k; y < hy + 2 * k; y++) {
                for (int x = hx - k; x < hx + 2 * k; x++) {
                    if (x < 0 || y < 0 || x >= w || y >= h) continue;
                    bool core = x >= hx && x < hx + k && y >= hy && y < hy + k;
                    int i = y * stride + x * 4;
                    bgra[i] = 255; bgra[i + 1] = (byte)(core ? 110 : 255); bgra[i + 2] = (byte)(core ? 30 : 255); bgra[i + 3] = 255;
                }
            }
        }
        public static byte[] Png(byte[] png, string hue, int hx, int hy, bool dot) {
            using (var input = new MemoryStream(png))
            using (var bmp = new Bitmap(input)) {
                var rect = new Rectangle(0, 0, bmp.Width, bmp.Height);
                var data = bmp.LockBits(rect, ImageLockMode.ReadWrite, PixelFormat.Format32bppArgb);
                var buf = new byte[Math.Abs(data.Stride) * bmp.Height];
                Marshal.Copy(data.Scan0, buf, 0, buf.Length);
                Paint(buf, Math.Abs(data.Stride), bmp.Width, bmp.Height, hue);
                if (dot) Mark(buf, Math.Abs(data.Stride), bmp.Width, bmp.Height, hx, hy);
                Marshal.Copy(buf, 0, data.Scan0, buf.Length);
                bmp.UnlockBits(data);
                using (var output = new MemoryStream()) {
                    bmp.Save(output, ImageFormat.Png);
                    return output.ToArray();
                }
            }
        }
        // .cur: 6바이트 머리 + 이미지마다 16바이트 항목(핫스팟·크기·위치) + PNG 들
        public static byte[] Cur(byte[] cur, string hue, bool dot) {
            int count = BitConverter.ToUInt16(cur, 4);
            var entries = new List<byte[]>();
            var images = new List<byte[]>();
            for (int i = 0; i < count; i++) {
                int e = 6 + 16 * i;
                int size = BitConverter.ToInt32(cur, e + 8), offset = BitConverter.ToInt32(cur, e + 12);
                var image = new byte[size];
                Buffer.BlockCopy(cur, offset, image, 0, size);
                images.Add(Png(image, hue, BitConverter.ToUInt16(cur, e + 4), BitConverter.ToUInt16(cur, e + 6), dot));
                var entry = new byte[16];
                Buffer.BlockCopy(cur, e, entry, 0, 16);
                entries.Add(entry);
            }
            using (var o = new MemoryStream()) {
                o.Write(cur, 0, 6);
                int at = 6 + 16 * count;
                for (int i = 0; i < count; i++) {
                    BitConverter.GetBytes(images[i].Length).CopyTo(entries[i], 8);
                    BitConverter.GetBytes(at).CopyTo(entries[i], 12);
                    o.Write(entries[i], 0, 16);
                    at += images[i].Length;
                }
                foreach (var image in images) o.Write(image, 0, image.Length);
                return o.ToArray();
            }
        }
        // 칸마다 따로 칠하므로 코어 수만큼 나눠 돌린다. 정적 상태가 없어 스레드끼리 안 부딪힌다
        public static byte[][] Many(byte[][] files, string hue, bool[] dots) {
            var o = new byte[files.Length][];
            System.Threading.Tasks.Parallel.For(0, files.Length, i => {
                var f = files[i];
                bool ani = f.Length >= 4 && f[0] == 'R' && f[1] == 'I' && f[2] == 'F' && f[3] == 'F';
                o[i] = ani ? Ani(f, hue, dots[i]) : Cur(f, hue, dots[i]);
            });
            return o;
        }
        static void Chunk(Stream s, string id, byte[] data) {
            s.Write(Encoding.ASCII.GetBytes(id), 0, 4);
            s.Write(BitConverter.GetBytes(data.Length), 0, 4);
            s.Write(data, 0, data.Length);
            if (data.Length % 2 == 1) s.WriteByte(0);
        }
        // .ani: RIFF ACON 안의 LIST fram 에 든 icon 조각(= .cur)마다 다시 칠하고 나머지 조각은 그대로 둔다
        public static byte[] Ani(byte[] ani, string hue, bool dot) {
            using (var body = new MemoryStream()) {
                body.Write(ani, 8, 4);
                int pos = 12;
                while (pos + 8 <= ani.Length) {
                    string id = Encoding.ASCII.GetString(ani, pos, 4);
                    int size = BitConverter.ToInt32(ani, pos + 4), start = pos + 8;
                    if (id == "LIST" && Encoding.ASCII.GetString(ani, start, 4) == "fram") {
                        using (var list = new MemoryStream()) {
                            list.Write(ani, start, 4);
                            int p = start + 4, end = start + size;
                            while (p + 8 <= end) {
                                string cid = Encoding.ASCII.GetString(ani, p, 4);
                                int cs = BitConverter.ToInt32(ani, p + 4);
                                var chunk = new byte[cs];
                                Buffer.BlockCopy(ani, p + 8, chunk, 0, cs);
                                Chunk(list, cid, cid == "icon" ? Cur(chunk, hue, dot) : chunk);
                                p += 8 + cs + (cs % 2);
                            }
                            Chunk(body, "LIST", list.ToArray());
                        }
                    } else {
                        var chunk = new byte[size];
                        Buffer.BlockCopy(ani, start, chunk, 0, size);
                        Chunk(body, id, chunk);
                    }
                    pos = start + size + (size % 2);
                }
                var b = body.ToArray();
                using (var o = new MemoryStream()) {
                    o.Write(Encoding.ASCII.GetBytes("RIFF"), 0, 4);
                    o.Write(BitConverter.GetBytes(b.Length), 0, 4);
                    o.Write(b, 0, b.Length);
                    return o.ToArray();
                }
            }
        }
        // CTM1 binds the visible source-separated alpha contributions to this exact
        // normalized ANI. No marker-bit, color, or neighbor classification is used.
        const int MaskRawLength = 2949160;
        const int MaskMaxCompressed = MaskRawLength + 65536;
        static void Require(bool ok, string what) {
            if (!ok) throw new InvalidDataException("CTM1: " + what);
        }
        static string Hex(byte[] bytes) {
            return BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant();
        }
        static string Digest(byte[] bytes) {
            using (var h = System.Security.Cryptography.SHA256.Create()) return Hex(h.ComputeHash(bytes));
        }
        static byte[] Slice(byte[] data, int start, int count) {
            Require(start >= 0 && count >= 0 && start <= data.Length - count, "invalid extent");
            byte[] result = new byte[count];
            Buffer.BlockCopy(data, start, result, 0, count);
            return result;
        }
        static byte[] UnpackMask(byte[] gzip, string expectedSha) {
            Require(gzip != null && gzip.Length >= 18 && gzip.Length <= MaskMaxCompressed, "compressed length");
            Require(Digest(gzip) == expectedSha, "sidecar digest");
            Require(gzip[0] == 31 && gzip[1] == 139 && gzip[2] == 8, "gzip header");
            byte[] raw = new byte[MaskRawLength];
            using (var source = new MemoryStream(gzip, false))
            using (var dec = new System.IO.Compression.GZipStream(source, System.IO.Compression.CompressionMode.Decompress)) {
                int p = 0;
                while (p < raw.Length) {
                    int n = dec.Read(raw, p, raw.Length - p);
                    if (n <= 0) break;
                    p += n;
                }
                Require(p == raw.Length && dec.ReadByte() == -1, "uncompressed length");
            }
            // Bound the gzip trailer too; the exact digest is independently checked.
            Require(BitConverter.ToUInt32(gzip, gzip.Length - 4) == MaskRawLength, "gzip ISIZE");
            uint crc = 0xffffffff;
            var crcTable = new uint[256];
            for (uint n=0;n<256;n++) { uint x=n;for(int bit=0;bit<8;bit++)x=(x&1)!=0?(x>>1)^0xedb88320u:x>>1;crcTable[n]=x;}
            foreach (byte v in raw) crc=(crc>>8)^crcTable[(crc^v)&255];
            Require((crc ^ 0xffffffffu) == BitConverter.ToUInt32(gzip, gzip.Length - 8), "gzip CRC");
            Require(Encoding.ASCII.GetString(raw, 0, 4) == "CTM1" &&
                raw[4] == 48 && raw[5] == 32 && raw[6] == 64 && raw[7] == 0, "format/dimensions");
            return raw;
        }
        static byte ClipByte(double x) {
            return (byte)Math.Max(0, Math.Min(255, Math.Floor(x + 0.5)));
        }
        // HSL: animal hue rotation and continuous saturation enhancement for an
        // absolute glyph hue. Preserve lightness; never threshold low saturation.
        static void LayerColor(byte[] rgba, int i, int value, bool absolute, double[] o) {
            double r = rgba[i] / 255.0, g = rgba[i+1] / 255.0, b = rgba[i+2] / 255.0;
            double max = Math.Max(r, Math.Max(g, b)), min = Math.Min(r, Math.Min(g, b));
            double l = (max + min) / 2, c = max - min, s = 0, h = 0;
            if (c != 0) {
                s = l > .5 ? c / (2 - max - min) : c / (max + min);
                if (max == r) h = (g - b) / c + (g < b ? 6 : 0);
                else if (max == g) h = (b - r) / c + 2;
                else h = (r - g) / c + 4;
            }
            if (c == 0 && !absolute) { o[0]=rgba[i]; o[1]=rgba[i+1]; o[2]=rgba[i+2]; return; }
            if (absolute) { h = value / 360.0; s = s + (1 - s) * .65; }
            else { h = h / 6 + value / 360.0; h -= Math.Floor(h); }
            double q = l < .5 ? l * (1 + s) : l + s - l * s, p = 2 * l - q;
            o[0] = ClipByte(Hue2(p,q,h + 1.0/3) * 255);
            o[1] = ClipByte(Hue2(p,q,h) * 255);
            o[2] = ClipByte(Hue2(p,q,h - 1.0/3) * 255);
        }
        // Inputs are straight RGBA; visible layer alpha weights already account
        // for actual depth/occlusion and antialiasing. Only the selected region
        // contributes a delta to the authoritative native baseline.
        public static byte[] MaskedPixels(byte[] basis, byte[] animal, byte[] glyph, int deg, int to) {
            Require(basis != null && animal != null && glyph != null && basis.Length % 4 == 0 &&
                animal.Length == basis.Length && glyph.Length == basis.Length, "pixel extent");
            Require(deg >= 0 && deg <= 359 && to >= 0 && to <= 359, "hue range");
            var result = (byte[])basis.Clone();
            var ac = new double[3]; var gc = new double[3];
            for (int i = 0; i < basis.Length; i += 4) {
                int ca = animal[i+3], ga = glyph[i+3], alpha = basis[i+3];
                Require(ca + ga == alpha, "alpha conservation");
                if (alpha == 0 || (deg == 0 && to == 0)) continue;
                if (ca == 0) {
                    if (to == 0) continue;
                    LayerColor(basis,i,to,true,gc);
                    for (int k = 0; k < 3; k++) result[i+k] = ClipByte(gc[k]);
                } else if (ga == 0) {
                    if (deg == 0) continue;
                    LayerColor(basis,i,deg,false,ac);
                    for (int k = 0; k < 3; k++) result[i+k] = ClipByte(ac[k]);
                } else {
                    if (deg != 0) LayerColor(animal,i,deg,false,ac);
                    if (to != 0) LayerColor(glyph,i,to,true,gc);
                    for (int k = 0; k < 3; k++) {
                        double v = basis[i+k];
                        if (deg != 0) v += ca * (ac[k] - animal[i+k]) / alpha;
                        if (to != 0) v += ga * (gc[k] - glyph[i+k]) / alpha;
                        result[i+k] = ClipByte(v);
                    }
                }
            }
            return result;
        }
        static bool EqualBytes(byte[] a, byte[] b) {
            if (a.Length != b.Length) return false;
            for (int i=0; i<a.Length; i++) if (a[i]!=b[i]) return false;
            return true;
        }
        // Normalized public cursor PNGs are noninterlaced 8-bit RGBA. Use a
        // bounded straight-byte codec instead of GDI+ (which can discard RGB
        // at alpha zero or round partially transparent pixels).
        static uint Big32(byte[] a,int p) {
            Require(p>=0 && p<=a.Length-4,"PNG extent");
            return ((uint)a[p]<<24)|((uint)a[p+1]<<16)|((uint)a[p+2]<<8)|a[p+3];
        }
        static byte[] BigBytes(uint v) { return new byte[]{(byte)(v>>24),(byte)(v>>16),(byte)(v>>8),(byte)v}; }
        static uint Crc(byte[] a) {
            uint crc=0xffffffff;foreach(byte x in a){crc^=x;for(int k=0;k<8;k++)crc=(crc&1)!=0?(crc>>1)^0xedb88320u:crc>>1;}return crc^0xffffffffu;
        }
        static uint Adler(byte[] a) {
            uint x=1,y=0;foreach(byte b in a){x=(x+b)%65521;y=(y+x)%65521;}return (y<<16)|x;
        }
        static int Paeth(int a,int b,int c) {
            int p=a+b-c,pa=Math.Abs(p-a),pb=Math.Abs(p-b),pc=Math.Abs(p-c);
            return pa<=pb && pa<=pc?a:pb<=pc?b:c;
        }
        public static byte[] ReadMaskPng(byte[] png, int s) {
            byte[] signature={137,80,78,71,13,10,26,10};
            Require((s==32||s==64) && png!=null && png.Length>=45 && EqualBytes(Slice(png,0,8),signature),"PNG expected");
            bool header=false,end=false;int p=8;
            using(var ids=new MemoryStream()) {
                while(p<png.Length){
                    Require(p<=png.Length-12,"PNG chunk header");uint count=Big32(png,p);Require(count<=(uint)(png.Length-p-12),"PNG chunk extent");
                    int n=(int)count;string type=Encoding.ASCII.GetString(png,p+4,4);
                    Require(Big32(png,p+8+n)==Crc(Slice(png,p+4,n+4)),"PNG CRC");
                    if(type=="IHDR"){
                        Require(!header&&p==8&&n==13&&Big32(png,p+8)==s&&Big32(png,p+12)==s&&png[p+16]==8&&png[p+17]==6&&png[p+18]==0&&png[p+19]==0&&png[p+20]==0,"PNG RGBA format");
                        header=true;
                    } else if(type=="IDAT"){
                        Require(header&&!end&&ids.Length+n<=1024*1024,"PNG data bound");ids.Write(png,p+8,n);
                    } else if(type=="IEND"){
                        Require(header&&n==0&&p+12==png.Length,"PNG end");end=true;
                    } else {
                        Require(type.Length==4 && (type[0]&32)!=0,"unknown critical PNG chunk");
                    }
                    p+=n+12;
                }
                byte[] comp=ids.ToArray();Require(end&&comp.Length>=6,"PNG data");
                Require((comp[0]&15)==8 && ((comp[0]<<8)+comp[1])%31==0 && (comp[1]&32)==0,"PNG zlib header");
                byte[] scan=new byte[s*(1+s*4)];
                using(var stream=new MemoryStream(comp,2,comp.Length-6))
                using(var deflate=new System.IO.Compression.DeflateStream(stream,System.IO.Compression.CompressionMode.Decompress)){
                    int n=0;while(n<scan.Length){int k=deflate.Read(scan,n,scan.Length-n);if(k<=0)break;n+=k;}
                    Require(n==scan.Length&&deflate.ReadByte()==-1,"PNG decoded length");
                }
                Require(Adler(scan)==Big32(comp,comp.Length-4),"PNG Adler");
                int stride=s*4;byte[] ar=new byte[s*stride];
                for(int y=0;y<s;y++){
                    int k=y*(stride+1),filter=scan[k];Require(filter<=4,"PNG row filter");
                    for(int x=0;x<stride;x++){
                        int i=y*stride+x,a=x>=4?ar[i-4]:0,b=y>0?ar[i-stride]:0,c=x>=4&&y>0?ar[i-stride-4]:0;
                        int v=filter==1?a:filter==2?b:filter==3?(a+b)/2:filter==4?Paeth(a,b,c):0;
                        ar[i]=(byte)(scan[k+x+1]+v);
                    }
                }
                return ar;
            }
        }
        static void PngChunk(Stream s,string type,byte[] data){
            byte[] t=Encoding.ASCII.GetBytes(type),b=new byte[data.Length+4];Buffer.BlockCopy(t,0,b,0,4);Buffer.BlockCopy(data,0,b,4,data.Length);
            byte[] len=BigBytes((uint)data.Length),crc=BigBytes(Crc(b));s.Write(len,0,4);s.Write(b,0,b.Length);s.Write(crc,0,4);
        }
        static byte[] WriteRGBA(byte[] rgba,int s,int hx,int hy,bool dot){
            byte[] result=(byte[])rgba.Clone();
            if(dot){
                // Mark takes BGRA; convert the independent output only.
                for(int i=0;i<result.Length;i+=4){byte r=result[i];result[i]=result[i+2];result[i+2]=r;}
                Mark(result,s*4,s,s,hx,hy);
                for(int i=0;i<result.Length;i+=4){byte r=result[i];result[i]=result[i+2];result[i+2]=r;}
            }
            // Sub filter (per byte, previous RGBA pixel) gives the deflater
            // efficient coherent color spans while preserving every raw byte.
            int stride=s*4;byte[] scan=new byte[s*(stride+1)];
            for(int y=0;y<s;y++){int k=y*(stride+1);scan[k]=1;for(int x=0;x<stride;x++)scan[k+x+1]=(byte)(result[y*stride+x]-(x>=4?result[y*stride+x-4]:0));}
            byte[] comp;using(var stream=new MemoryStream()){
                using(var deflate=new System.IO.Compression.DeflateStream(stream,System.IO.Compression.CompressionMode.Compress,true))deflate.Write(scan,0,scan.Length);
                comp=stream.ToArray();
            }
            using(var output=new MemoryStream()){
                byte[] signature={137,80,78,71,13,10,26,10};output.Write(signature,0,8);
                byte[] header=new byte[13];BigBytes((uint)s).CopyTo(header,0);BigBytes((uint)s).CopyTo(header,4);header[8]=8;header[9]=6;PngChunk(output,"IHDR",header);
                byte[] zlib=new byte[comp.Length+6];zlib[0]=0x78;zlib[1]=0x9c;comp.CopyTo(zlib,2);BigBytes(Adler(scan)).CopyTo(zlib,comp.Length+2);
                PngChunk(output,"IDAT",zlib);PngChunk(output,"IEND",new byte[0]);byte[] png=output.ToArray();
                Require(EqualBytes(ReadMaskPng(png,s),result),"encoded RGBA parity");return png;
            }
        }
        static byte[] MaskCur(byte[] cur, byte[] raw, int frame, int deg, int to, bool dot, int[,] hotspot) {
            Require(frame >= 0 && frame < 48 && cur.Length >= 38 &&
                BitConverter.ToUInt16(cur,0)==0 && BitConverter.ToUInt16(cur,2)==2 && BitConverter.ToUInt16(cur,4)==2, "CUR frame/directory");
            var entries=new List<byte[]>(); var images=new List<byte[]>(); int previousEnd=38;
            for (int j=0;j<2;j++) {
                int e=6+16*j, s=j==0?32:64;
                Require(cur[e]==s && cur[e+1]==s,"CUR native sizes");
                int hx=BitConverter.ToUInt16(cur,e+4),hy=BitConverter.ToUInt16(cur,e+6);
                int len=BitConverter.ToInt32(cur,e+8),off=BitConverter.ToInt32(cur,e+12);
                Require(hx<s && hy<s && len>0 && off==previousEnd && off<=cur.Length-len,"CUR bounds/hotspot");
                if(frame==0){hotspot[j,0]=hx;hotspot[j,1]=hy;}
                else Require(hx==hotspot[j,0] && hy==hotspot[j,1],"hotspot changed");
                previousEnd=off+len;
                byte[] img=Slice(cur,off,len), basePixels=ReadMaskPng(img,s);
                int bytes=s*s*4, block=48*bytes, start=40+(j==0?0:3*48*32*32*4)+frame*bytes;
                byte[] basis=Slice(raw,start,bytes),animal=Slice(raw,start+block,bytes),glyph=Slice(raw,start+2*block,bytes);
                Require(EqualBytes(basePixels,basis),"baseline RGBA mismatch");
                byte[] painted=MaskedPixels(basis,animal,glyph,deg,to);
                images.Add(!dot && EqualBytes(painted,basis)?img:WriteRGBA(painted,s,hx,hy,dot));
                entries.Add(Slice(cur,e,16));
            }
            Require(previousEnd==cur.Length,"CUR trailing data");
            if(!dot && deg==0 && to==0)return cur;
            using(var o=new MemoryStream()) {
                o.Write(cur,0,6);int at=38;
                for(int j=0;j<2;j++){BitConverter.GetBytes(images[j].Length).CopyTo(entries[j],8);BitConverter.GetBytes(at).CopyTo(entries[j],12);o.Write(entries[j],0,16);at+=images[j].Length;}
                foreach(var img in images)o.Write(img,0,img.Length);
                return o.ToArray();
            }
        }
        public static byte[] MaskedAni(byte[] ani, byte[] gzip, string expectedAniSha, string expectedSidecarSha, string hue, bool dot) {
            Require(ani!=null && ani.Length>=12 && ani.Length<=8*1024*1024,"ANI extent");
            Require(Digest(ani)==expectedAniSha,"ANI digest");
            var raw=UnpackMask(gzip,expectedSidecarSha);
            Require(Hex(Slice(raw,8,32))==expectedAniSha,"ANI binding");
            Require(!String.IsNullOrEmpty(hue) && hue[0]=='m',"mask hue token");
            var hueParts=hue.Substring(1).Split('.');int deg,to;
            Require(hueParts.Length==2 && Int32.TryParse(hueParts[0],out deg) && Int32.TryParse(hueParts[1],out to),"mask hue syntax");
            deg=Int32.Parse(hueParts[0]);to=Int32.Parse(hueParts[1]);Require(deg>=0 && deg<=359 && to>=0 && to<=359,"mask hue range");
            // Defense in depth: even direct/stale m tokens cannot tint cat art.
            deg=0;
            Require(Encoding.ASCII.GetString(ani,0,4)=="RIFF" && Encoding.ASCII.GetString(ani,8,4)=="ACON" && BitConverter.ToInt32(ani,4)==ani.Length-8,"RIFF header");
            int frame=0,pos=12;bool header=false,rates=false,seq=false,frames=false;var hs=new int[2,2];
            using(var body=new MemoryStream()) {
                body.Write(ani,8,4);
                while(pos<ani.Length) {
                    Require(pos<=ani.Length-8,"chunk header");
                    string id=Encoding.ASCII.GetString(ani,pos,4);int size=BitConverter.ToInt32(ani,pos+4),start=pos+8;
                    Require(size>=0 && size<=ani.Length-start && (size%2==0 || size<ani.Length-start),"chunk extent");
                    if(id=="anih"){
                        Require(!header && size==36 && BitConverter.ToInt32(ani,start)==36 && BitConverter.ToInt32(ani,start+4)==48 && BitConverter.ToInt32(ani,start+8)==48,"ANI frames/steps");header=true;
                    } else if(id=="rate"){
                        Require(!rates && size==192,"ANI rate length");for(int i=0;i<48;i++)Require(BitConverter.ToInt32(ani,start+4*i)==(i%2==0?2:3),"ANI timing");rates=true;
                    } else if(id=="seq "){
                        Require(!seq && size==192,"ANI sequence length");for(int i=0;i<48;i++)Require(BitConverter.ToInt32(ani,start+4*i)==i,"ANI sequence");seq=true;
                    }
                    if(id=="LIST" && size>=4 && Encoding.ASCII.GetString(ani,start,4)=="fram"){
                        Require(!frames,"duplicate frames list");frames=true;
                        using(var list=new MemoryStream()){
                            list.Write(ani,start,4);int p=start+4,end=start+size;
                            while(p<end){
                                Require(p<=end-8 && Encoding.ASCII.GetString(ani,p,4)=="icon","frame chunk");int n=BitConverter.ToInt32(ani,p+4);
                                Require(n>0 && n<=end-p-8 && n+(n%2)<=end-p-8 && frame<48,"frame extent");
                                Chunk(list,"icon",MaskCur(Slice(ani,p+8,n),raw,frame++,deg,to,dot,hs));p+=8+n+(n%2);
                            }
                            Chunk(body,id,list.ToArray());
                        }
                    }else Chunk(body,id,Slice(ani,start,size));
                    pos=start+size+(size%2);
                }
                Require(pos==ani.Length && frame==48 && header && rates && seq && frames,"ANI completeness");
                if(deg==0 && to==0 && !dot)return ani;
                byte[] b=body.ToArray();using(var output=new MemoryStream()){output.Write(Encoding.ASCII.GetBytes("RIFF"),0,4);output.Write(BitConverter.GetBytes(b.Length),0,4);output.Write(b,0,b.Length);return output.ToArray();}
            }
        }
    }
}
'@

# ── 구성표 ──────────────────────────────────────────────────────────────
function Install-Scheme($id, $name, $ext, [string]$hue, $shape, $dots) {
    $key = if ($shape) { "$shape-$id" } else { $id }
    if ($hue) { $key = "$key-h$hue" }
    $dotToken = Get-DotToken $dots
    if ($dotToken) { $key = "$key-$dotToken" }
    $dest = Join-Path $root $key
    $files = @($slots.Values)
    $n = $files.Count
    $data = New-Object 'object[]' $n
    $from = @(foreach ($file in $files) { if ($shape) { "$base/dist/$shape/$id/$file.$ext" } else { "$base/dist/$id/$file.$ext" } })
    $tasks = @(foreach ($uri in $from) { Start-Get $uri })
    for ($i = 0; $i -lt $n; $i++) { $data[$i] = Receive-Bytes $tasks[$i] $from[$i] }
    # 모양이 안 바꾸는 칸(크기 조정·링크 등)은 모양 쪽에 파일을 두지 않았다. 없는 칸만 기본 것을 다시 한꺼번에 받는다
    $miss = @(for ($i = 0; $i -lt $n; $i++) { if ($shape -and $null -eq $data[$i]) { $i } })
    foreach ($i in $miss) { $from[$i] = "$base/dist/$id/$($files[$i]).$ext"; $tasks[$i] = Start-Get $from[$i] }
    foreach ($i in $miss) { $data[$i] = Receive-Bytes $tasks[$i] $from[$i] }
    $paint = @()
    for ($i = 0; $i -lt $n; $i++) {
        $head = $data[$i]
        if ($null -eq $head) { throw "받기 실패 $($from[$i]) (HTTP 404)" }
        $isCur = $head.Length -ge 22 -and $head[0] -eq 0 -and $head[1] -eq 0 -and $head[2] -eq 2 -and $head[3] -eq 0
        $isAni = $head.Length -ge 12 -and [Text.Encoding]::ASCII.GetString($head, 0, 4) -eq 'RIFF' -and [Text.Encoding]::ASCII.GetString($head, 8, 4) -eq 'ACON'
        if (-not (($ext -eq 'cur' -and $isCur) -or ($ext -eq 'ani' -and $isAni))) { throw "$($files[$i]).$ext 가 커서 파일이 아님" }
        # 점은 고른 칸에만 찍는다 (시안 페이지의 '클릭 점')
        if ($hue -or ($dots -and $dots -ccontains $files[$i])) { $paint += $i }
    }
    if ($paint.Count) {
        Initialize-CSharp
        $src = New-Object 'byte[][]' $paint.Count
        $marks = New-Object 'bool[]' $paint.Count
        for ($k = 0; $k -lt $paint.Count; $k++) { $src[$k] = $data[$paint[$k]]; $marks[$k] = $dots -and $dots -ccontains $files[$paint[$k]] }
        if ($hue -cmatch '^m') {
            if ($ext -cne 'ani' -or $shape) { throw 'CTM1 은 기본 냥이 애니 구성표 전용' }
            $manifest = Get-CatTintManifest
            $schemeMasks = $manifest.schemes.PSObject.Properties[$id]
            if (-not $schemeMasks) { throw "CTM1 구성표 없음: $id" }
            $maskRecords = @(); $maskUris = @(); $maskTasks = @()
            for ($k = 0; $k -lt $paint.Count; $k++) {
                $rid = $files[$paint[$k]]
                $prop = $schemeMasks.Value.PSObject.Properties[$rid]
                if (-not $prop) { throw "CTM1 역할 없음: $id/$rid" }
                $record = $prop.Value
                if ($record.ani_sha256 -cnotmatch '^[0-9a-f]{64}$' -or $record.sidecar_sha256 -cnotmatch '^[0-9a-f]{64}$' -or
                    $record.native_frames_verified -ne 96 -or $record.gz_bytes -lt 18 -or $record.gz_bytes -gt 3014696 -or
                    $record.gz_bytes -ne [int]$record.gz_bytes) { throw "CTM1 역할 목록 오류: $id/$rid" }
                $maskRecords += $record
                $maskUris += "$base/cat-tint/$id/$rid.ctm.gz"
                $maskTasks += Start-BoundedGet $maskUris[-1]
            }
            $colored = New-Object 'byte[][]' $paint.Count
            for ($k = 0; $k -lt $paint.Count; $k++) {
                $record = $maskRecords[$k]
                [byte[]]$mask = Receive-BoundedBytes $maskTasks[$k] $maskUris[$k] 3014696 ([int]$record.gz_bytes)
                $colored[$k] = [CursorPlayground.Recolor]::MaskedAni($src[$k], $mask, $record.ani_sha256, $record.sidecar_sha256, $hue, $marks[$k])
            }
        } else {
            $colored = [CursorPlayground.Recolor]::Many($src, $hue, $marks)
        }
        for ($k = 0; $k -lt $paint.Count; $k++) { $data[$paint[$k]] = $colored[$k] }
    }
    New-Item -ItemType Directory -Force $dest | Out-Null
    $paths = for ($i = 0; $i -lt $n; $i++) {
        $cur = Join-Path $dest "$($files[$i]).$ext"
        [IO.File]::WriteAllBytes($cur, $data[$i])
        $cur
    }
    if (-not (Test-Path $schemesKey)) { New-Item $schemesKey | Out-Null }
    New-ItemProperty -Path $schemesKey -Name "$prefix$name" -Value ($paths -join ',') -PropertyType ExpandString -Force | Out-Null
    $paths
}

function Set-Scheme($id, $name, $ext, [string]$hue, $shape, $dots) {
    $paths = @(Install-Scheme $id $name $ext $hue $shape $dots)
    $i = 0
    foreach ($slot in $slots.Keys) {
        New-ItemProperty -Path $cursorsKey -Name $slot -Value $paths[$i] -PropertyType ExpandString -Force | Out-Null
        $i++
    }
    Set-ItemProperty -Path $cursorsKey -Name '(default)' -Value "$prefix$name"
    New-ItemProperty -Path $cursorsKey -Name 'Scheme Source' -Value 1 -PropertyType DWord -Force | Out-Null
    Update-Cursors
}

function Get-OurSchemes {
    if (-not (Test-Path $schemesKey)) { return @() }
    @((Get-Item $schemesKey).GetValueNames() | Where-Object { $_.StartsWith($prefix) })
}

# 지금 쓰고 있지 않은 구성표와 그 커서 폴더만 지운다 (되돌린 곳이 우리 구성표면 그 파일은 남아야 함)
function Remove-UnusedSchemes {
    $c = Get-ItemProperty $cursorsKey
    foreach ($n in Get-OurSchemes) {
        if ($n -ne $c.'(default)') { Remove-ItemProperty -Path $schemesKey -Name $n }
    }
    $keep = if ($c.Arrow -and $c.Arrow.StartsWith("$root\")) { Split-Path $c.Arrow -Parent } else { $null }
    if (Test-Path $root) {
        Get-ChildItem $root -Directory | Where-Object { $_.FullName -ne $keep } | Remove-Item -Recurse -Force
    }
}

# 커서 파일에 32~128px 이미지가 다 들어 있어서, 크기를 바꾸면 윈도우가 맞는 이미지를 골라 씀
function Set-Size([int]$size) {
    Set-SystemCursorSize $size
    if (-not (Test-Path $accessKey)) { New-Item $accessKey | Out-Null }
    New-ItemProperty -Path $accessKey -Name CursorSize -Value (($size - 32) / 16 + 1) -PropertyType DWord -Force | Out-Null
}

function Save-VisitBackup($visit) {
    if (-not (Test-Path $initialFile)) { Save-State $initialFile '' }
    $saved = Read-State $visitFile
    if (-not $saved -or $saved.Visit -ne $visit) { Save-State $visitFile $visit }
}

function Reset-ToDefault {
    foreach ($slot in $slots.Keys) {
        New-ItemProperty -Path $cursorsKey -Name $slot -Value '' -PropertyType ExpandString -Force | Out-Null
    }
    Set-ItemProperty -Path $cursorsKey -Name '(default)' -Value ''
    New-ItemProperty -Path $cursorsKey -Name 'Scheme Source' -Value 0 -PropertyType DWord -Force | Out-Null
    Update-Cursors
}

function Get-StatusText {
    $current = (Get-ItemProperty $cursorsKey).'(default)'
    if (-not $current) { $current = '없음 (칸을 직접 고른 상태이거나 윈도우 기본)' }
    $installed = @(Get-OurSchemes | ForEach-Object { $_.Substring($prefix.Length) })
    $installedText = if ($installed) { $installed -join ', ' } else { '없음' }
    $visit = Read-State $visitFile
    $visitText = if ($visit) {
        $name = ($visit.Values | ForEach-Object { $_ } | Where-Object { $_.Name -eq '' }).Value
        if ($name) { $name } else { '구성표 없음 (윈도우 기본이거나 칸을 직접 고른 상태)' }
    } else { '없음' }
    $initialText = if (Test-Path $initialFile) { '있음' } else { '없음' }
    $size = (Get-ItemProperty $cursorsKey).CursorBaseSize
    if (-not $size) { $size = 32 }
    $tasks = @(Get-Schedule | ForEach-Object { $_.TaskName } | Sort-Object)
    $scheduleText = $(if ($tasks) { $tasks -join ', ' } else { '꺼짐' })
    "지금 적용된 구성표: $current`n포인터 크기: ${size}px`n받아 둔 구성표: $installedText`n원래대로 누르면 돌아갈 곳: $visitText`n설치할 때 상태 백업: $initialText`n시간대별 자동 전환: $scheduleText"
}

# ── 시간대별 자동 전환 ──────────────────────────────────────────────────
# 윈도우 작업 스케줄러에 하루 한 번짜리 작업을 만든다. 관리자 권한 없이 내 계정에만 등록됨
$taskPath = '\cursor-playground\'

function Get-Schedule {
    @(Get-ScheduledTask -TaskPath $taskPath -ErrorAction SilentlyContinue)
}

function Clear-Schedule {
    foreach ($task in Get-Schedule) { Unregister-ScheduledTask -InputObject $task -Confirm:$false }
}

function Set-Schedule($slots) {
    Clear-Schedule
    foreach ($slot in $slots) {
        $argument = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`" -Apply $($slot.Id)"
        if ($slot.Hue) { $argument += " -Hue $($slot.Hue)" }
        if ($slot.Shape) { $argument += " -Shape $($slot.Shape)" }
        $dotToken = Get-DotToken $slot.Dots
        if ($dotToken -ceq 'dot') { $argument += ' -Dot' } elseif ($dotToken) { $argument += " -DotSlots $($dotToken.Substring(4))" }
        $action = New-ScheduledTaskAction -Execute "$PSHOME\powershell.exe" -Argument $argument
        $trigger = New-ScheduledTaskTrigger -Daily -At ([datetime]::Today.AddHours($slot.Hour))
        # 배터리로 돌 때도, 컴퓨터가 꺼져 있어 놓친 시각도 켜지면 한 번 실행
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
        Register-ScheduledTask -TaskName "$($slot.Hour)시 $($slot.Name)" -TaskPath $taskPath -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    }
}

# ── 진입점 ──────────────────────────────────────────────────────────────
# 주소로 불렸는데 다른 인자가 섞여 있으면 (따옴표를 깨고 -Setup 등을 끼워 넣는 시도) 아무것도 하지 않는다
if ($PSBoundParameters.ContainsKey('Url') -and $PSBoundParameters.Count -gt 1) {
    Notify "알 수 없는 요청이라 무시함`n$Url" -IsError
    return
}

if ($Setup) {
    New-Item -Path "$linkKey\shell\open\command" -Force | Out-Null
    Set-ItemProperty -Path $linkKey -Name '(default)' -Value 'URL:cursor-playground'
    Set-ItemProperty -Path $linkKey -Name 'URL Protocol' -Value ''
    $command = "`"$PSHOME\powershell.exe`" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`" -Url `"%1`""
    Set-ItemProperty -Path "$linkKey\shell\open\command" -Name '(default)' -Value $command
    $made = -not (Test-Path $initialFile)
    if ($made) { Save-State $initialFile '' }
    ''
    '  cursor-playground 준비 끝'
    if ($made) { '  지금 마우스 포인터 설정을 백업함. 페이지 맨 아래 [완전 제거] 를 하면 여기로 돌아옴' }
    else { '  설치할 때 만든 백업이 있어서 그대로 둠' }
    '  이제 시안 페이지에서 구성표를 고르고 [적용] 을 누르면 됨'
    ''
    return
}

# 자동 전환 작업이 부르는 길. 되돌릴 자리(방문 백업)는 건드리지 않는다
if ($Apply) {
    $entry = Get-Scheme $Apply
    if (-not $entry) { return }
    # $Shape 는 [string] 파라미터라 같은 이름(대소문자 무시)의 변수에 객체를 넣으면 문자열이 된다
    $shapeEntry = if ($Shape) { Get-Shape $Shape $entry } else { $null }
    # An empty array written by an if-expression is unrolled into no output
    # ($null). Keep valid no-dot scheduled requests distinct from invalid tokens.
    $dots = @()
    if ($DotSlots) { $dots = Get-DotFiles "dot.$DotSlots" }
    elseif ($Dot) { $dots = @('hand') }
    if ($null -eq $dots) { return }
    # $Hue is a typed [string] parameter; do not coerce a rejection ($null) to original color.
    $resolvedHue = Get-SchemeHue $entry $Hue
    if ($null -eq $resolvedHue) { return }
    $name = Get-SchemeName $entry $resolvedHue $shapeEntry $dots
    Set-Scheme $Apply $name $(if ($entry.animated -eq $true) { 'ani' } else { 'cur' }) $resolvedHue $(if ($shapeEntry) { $shapeEntry.id }) $dots
    return
}

if (-not $PSBoundParameters.ContainsKey('Url')) {
    'cursor-playground 처리 스크립트. 직접 실행하지 말고 시안 페이지 버튼으로 씀'
    return
}

try {
    # 색조 범위는 함수를 안 부르고 잰다 — 함수 안의 -cmatch 가 여기 $Matches 를 건드릴까 봐 (-split 은 안 건드린다)
    if ($Url -cmatch $applyPattern -and -not @("$($Matches[4])".TrimStart('m') -split '\.' | Where-Object { [int]('0' + $_) -gt 359 }).Count) {
        $id = $Matches[1]; $visit = $Matches[2]; $size = $Matches[3]; $hueRaw = $Matches[4]; $shapeId = $Matches[5]; $dots = Get-DotFiles $Matches[6]
        Request-List 'schemes.json'
        if ($shapeId) { Request-List 'shapes.json' }   # 두 목록을 같이 받는다
        $entry = Get-Scheme $id
        if (-not $entry) { Notify "알 수 없는 구성표라 무시함`n$id" -IsError; return }
        $shapeEntry = if ($shapeId) { Get-Shape $shapeId $entry } else { $null }
        $resolvedHue = Get-SchemeHue $entry $hueRaw
        # 모르는 모양은 기본 모양으로 적용한다. 2026-10-04 모양 다섯을 지웠는데, 그 이름이 박힌 예약·주소가 PC 에 남아 있다
        if ($null -eq $resolvedHue) { Notify "알 수 없는 색조 요청이라 무시함" -IsError; return }
        if ($null -eq $dots) { Notify "알 수 없는 클릭 점 칸이라 무시함`n$($Matches[6])" -IsError; return }
        $name = Get-SchemeName $entry $resolvedHue $shapeEntry $dots
        $ext = if ($entry.animated -eq $true) { 'ani' } else { 'cur' }
        Save-VisitBackup $visit
        # 마스크 검증 전에 시스템 크기를 바꾸지 않는다(누락/손상 시 원래 상태 유지).
        if ($size -and $resolvedHue -cnotmatch '^m') { Set-Size $size }
        Set-Scheme $id $name $ext $resolvedHue $(if ($shapeEntry) { $shapeEntry.id }) $dots
        if ($size -and $resolvedHue -cmatch '^m') { Set-Size $size }
        if ($env:CURSOR_PLAYGROUND_NO_POPUP) { "적용함: $prefix$name" }
    }
    elseif ($Url -cmatch '^cursor-playground://size/(32|48|64|96|128)/([a-z0-9]{16})/?$') {
        $size = $Matches[1]
        Save-VisitBackup $Matches[2]
        Set-Size $size
        Update-Cursors
        if ($env:CURSOR_PLAYGROUND_NO_POPUP) { "크기: $size" }
    }
    elseif ($Url -cmatch '^cursor-playground://restore/([a-z0-9]{16})/?$') {
        $visit = $Matches[1]
        $saved = Read-State $visitFile
        if (-not $saved -or $saved.Visit -ne $visit) {
            Notify '이번에 페이지를 연 뒤로 적용한 구성표가 없어서 되돌릴 게 없음.'
        } else {
            Restore-State $saved
            Remove-Item $visitFile
            Remove-UnusedSchemes
            $now = (Get-ItemProperty $cursorsKey).'(default)'
            if (-not $now) { $now = '구성표 없음 (윈도우 기본이거나 칸을 직접 고른 상태)' }
            Notify "페이지를 연 뒤 처음 적용하기 직전으로 되돌림.`n지금: $now"
        }
    }
    elseif ($Url -cmatch '^cursor-playground://status/?$') {
        Notify (Get-StatusText)
    }
    elseif ($Url -cmatch $schedulePattern) {
        $plan = @()   # $slots(칸 표)를 덮어쓰면 Get-DotFiles 가 칸 이름을 못 찾는다
        foreach ($part in ($Matches[2] -split '/' | Where-Object { $_ })) {
            # 맨 끝 -dot… 은 클릭 점. 모양이 없으면 넷째 칸이 점이라 먼저 떼어 낸다
            $bits = @($part -split '-')
            $dotToken = if ($bits.Count -gt 3 -and $bits[-1] -cmatch '^dot(\.|$)') { $bits[-1] } else { '' }
            if ($dotToken) { $bits = $bits[0..($bits.Count - 2)] }
            $dots = Get-DotFiles $dotToken
            $hour, $id, $hueRaw, $shapeId = $bits
            $entry = Get-Scheme $id
            $shapeEntry = if ($shapeId) { Get-Shape $shapeId $entry } else { $null }
            $resolvedHue = Get-SchemeHue $entry $hueRaw
            if (-not $entry -or [int]$hour -gt 23 -or $null -eq $resolvedHue -or $null -eq $dots) { Notify "알 수 없는 자동 전환 요청이라 무시함`n$part" -IsError; return }
            $plan += @{ Hour = [int]$hour; Id = $id; Hue = $resolvedHue; Shape = $(if ($shapeEntry) { $shapeEntry.id } else { '' }); Dots = $dots; Name = Get-SchemeName $entry $resolvedHue $shapeEntry $dots }
        }
        Set-Schedule $plan
        Notify "시간대별 자동 전환을 켬.`n`n$((Get-Schedule | ForEach-Object { $_.TaskName } | Sort-Object) -join "`n")"
    }
    elseif ($Url -cmatch '^cursor-playground://unschedule/?$') {
        Clear-Schedule
        Notify '시간대별 자동 전환을 끔.'
    }
    elseif ($Url -cmatch '^cursor-playground://settings/?$') {
        # 마우스 속성 창의 두 번째 탭(포인터)
        Start-Process -FilePath "$env:SystemRoot\System32\control.exe" -ArgumentList 'main.cpl,,1'
    }
    elseif ($Url -cmatch '^cursor-playground://unlink/?$') {
        $script:inMemory = $true   # 구운 dll 을 불러오면 이 창이 쥐고 있어 설치 폴더를 못 지운다
        $initial = Read-State $initialFile
        if ($initial) { Restore-State $initial }
        elseif ((Get-ItemProperty $cursorsKey).'(default)' -like 'cursor-playground *') { Reset-ToDefault }
        # 설치할 때도 우리 구성표를 쓰고 있었다면 파일이 곧 사라지므로 윈도우 기본으로 돌린다
        if ((Get-ItemProperty $cursorsKey).'(default)' -like 'cursor-playground *') { Reset-ToDefault }
        foreach ($n in Get-OurSchemes) { Remove-ItemProperty -Path $schemesKey -Name $n }
        Clear-Schedule
        if (Test-Path $linkKey) { Remove-Item $linkKey -Recurse -Force }
        if (Test-Path $root) { Remove-Item $root -Recurse -Force }
        Notify '설치할 때 상태로 되돌리고 웹 버튼 연결과 설치 폴더를 지움. 다시 쓰려면 페이지의 한 줄 설치부터.'
    }
    elseif (-not (Update-Self $Url)) {
        Notify "알 수 없는 요청이라 무시함`n$Url" -IsError
    }
} catch {
    Notify "처리 실패: $($_.Exception.Message)" -IsError
}

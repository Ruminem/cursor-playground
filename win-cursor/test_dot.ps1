# SPDX-License-Identifier: Apache-2.0
# handler.ps1 의 클릭 점(C# Recolor.Mark)을 dist 의 커서(손·화살표·모래시계)에 찍어 보고, 윈도우가 그 파일을 읽는지와
# 이미지마다 핫스팟 픽셀이 파란지 본다. C# 은 윈도우 PowerShell(5.1)에서만 컴파일되고 handler 도 5.1 로 돌아서
# CI 가 빌드 뒤에 5.1 로 부른다: powershell -NoProfile -ExecutionPolicy Bypass -File test_dot.ps1
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
. (Join-Path $PSScriptRoot 'handler.ps1')   # 주소 없이 부르면 안내 한 줄만 찍고 돌아온다. 함수는 남는다
Initialize-CSharp
Add-Type -AssemblyName System.Drawing
Add-Type @'
using System; using System.Runtime.InteropServices;
public static class DotLd {
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr LoadCursorFromFile(string name);
  [DllImport("user32.dll")] public static extern bool DestroyCursor(IntPtr h);
}
'@

$fail = 0
# 색상 분리 원화가 준비되기 전에는 이전 냥이 직접 주소/예약도 원본 적용.
$cat = @{id='cheesecatanim';category='냥이 · 애니'}
$dog = @{id='shibapic';category='댕댕이 · 애니'}
if ((Get-SchemeHue $cat '120.240') -cne '' -or (Get-SchemeHue $cat '120') -cne '' -or
    $null -ne (Get-Shape 'dart' $cat) -or (Get-SchemeHue $dog '120.240') -cne '120.240' -or
    $null -ne (Get-SchemeHue $cat '999.240') -or (Get-SchemeHue $cat 'm120.240') -cne 'm0.240' -or
    (Get-SchemeHue $cat 'm0.0') -cne '' -or (Get-SchemeHue $cat 'm120.0') -cne '' -or $null -ne (Get-SchemeHue $dog 'm120.240') -or
    $null -ne (Get-SchemeHue $cat 'm360.0')) {
    '냥이 원본 색상/모양 보호 실패'; $fail = 1
}
# .cur 안 이미지마다 핫스팟 픽셀이 점의 파랑(30,110,255)인지. $want 가 거짓이면 파랗지 않아야 한다 —
# 점을 안 찍은 커서가 걸리는지까지 봐야 이 검사가 아무것도 안 잡는 검사가 아님을 안다
function Test-Cur([byte[]]$cur, [string]$what, [bool]$want) {
    $count = [BitConverter]::ToUInt16($cur, 4)
    for ($i = 0; $i -lt $count; $i++) {
        $e = 6 + 16 * $i
        $hx = [BitConverter]::ToUInt16($cur, $e + 4); $hy = [BitConverter]::ToUInt16($cur, $e + 6)
        $size = [BitConverter]::ToInt32($cur, $e + 8); $offset = [BitConverter]::ToInt32($cur, $e + 12)
        $png = New-Object byte[] $size
        [Buffer]::BlockCopy($cur, $offset, $png, 0, $size)
        $bmp = [Drawing.Bitmap]::new([IO.MemoryStream]::new($png))
        $c = $bmp.GetPixel($hx, $hy)
        $blue = $c.A -eq 255 -and $c.R -eq 30 -and $c.G -eq 110 -and $c.B -eq 255
        "$what · $($bmp.Width)px · 핫스팟 ($hx,$hy) = ARGB($($c.A),$($c.R),$($c.G),$($c.B))"
        $bmp.Dispose()
        if ($blue -ne $want) { "  ↑ 점이 $(if ($want) { '없음' } else { '있음' })"; $script:fail = 1 }
    }
}
function Test-Load([byte[]]$bytes, [string]$ext, [string]$what) {
    $tmp = Join-Path $env:TEMP "cp-dot-test.$ext"
    [IO.File]::WriteAllBytes($tmp, $bytes)
    $h = [DotLd]::LoadCursorFromFile($tmp)
    if ($h -eq [IntPtr]::Zero) { "$what · 윈도우가 못 읽음"; $script:fail = 1 } else { [void][DotLd]::DestroyCursor($h) }
}
# .ani 의 첫 icon 조각(= .cur)
function First-Icon([byte[]]$ani) {
    $at = [Text.Encoding]::ASCII.GetString($ani).IndexOf('icon')
    $n = [BitConverter]::ToInt32($ani, $at + 4)
    $icon = New-Object byte[] $n
    [Buffer]::BlockCopy($ani, $at + 8, $icon, 0, $n)
    , $icon
}

# .cur 하나, 움직이는 구성표 하나. 색조를 같이 돌려도 점은 돌린 뒤에 찍혀 파랑 그대로여야 한다.
# 정지 구성표(분홍 등)를 2026-10-04 다 지워 dist 에 .cur 가 없다 — .ani 의 첫 조각이 곧 .cur 라 그걸 쓴다
$cur = First-Icon ([IO.File]::ReadAllBytes((Join-Path $PSScriptRoot 'dist\neonpulse\hand.ani')))
$ani = [IO.File]::ReadAllBytes((Join-Path $PSScriptRoot 'dist\heartbeat\hand.ani'))
Test-Cur $cur 'neonpulse 원본' $false
Test-Cur (First-Icon $ani) 'heartbeat 원본' $false
foreach ($deg in 0, 120) {
    $out = [CursorPlayground.Recolor]::Cur($cur, $deg, $true)
    Test-Load $out 'cur' "neonpulse 색조$deg 점"
    Test-Cur $out "neonpulse 색조$deg 점" $true
    $out = [CursorPlayground.Recolor]::Ani($ani, $deg, $true)
    Test-Load $out 'ani' "heartbeat 색조$deg 점"
    Test-Cur (First-Icon $out) "heartbeat 색조$deg 점" $true
}
# 손 말고 다른 칸에도 같은 점이 찍힌다. 화살표는 핫스팟이 (0,0) 구석이라 흰 테가 판 밖으로 나가는 자리,
# 모래시계는 핫스팟이 가운데인 자리
foreach ($slot in 'arrow', 'wait') {
    $one = First-Icon ([IO.File]::ReadAllBytes((Join-Path $PSScriptRoot "dist\neonpulse\$slot.ani")))
    Test-Cur $one "neonpulse $slot 원본" $false
    $out = [CursorPlayground.Recolor]::Cur($one, 0, $true)
    Test-Load $out 'cur' "neonpulse $slot 점"
    Test-Cur $out "neonpulse $slot 점" $true
}

# 주소 풀이: 시안 페이지가 뱉는 꼴을 handler 가 그대로 읽는지. 점 토큰은 링크 칸만(dot)과 칸 여럿(dot.arrow.hand).
# 칸 차례는 주소에 적힌 차례가 아니라 칸 표 차례로 맞춘다
$v = 'a1b2c3d4e5f60789'
$cases = @(
    @("cursor-playground://apply/neonpulse/$v/32/0", '', '', ''),
    @("cursor-playground://apply/neonpulse/$v/32/0/cutout", 'cutout', '', ''),
    @("cursor-playground://apply/neonpulse/$v/32/0/dot", '', 'dot', 'hand'),
    @("cursor-playground://apply/neonpulse/$v/48/120/cutout/dot", 'cutout', 'dot', 'hand'),
    @("cursor-playground://apply/neonpulse/$v/32/0/dot.arrow.wait.hand", '', 'dot.arrow.wait.hand', 'arrow,wait,hand'),
    @("cursor-playground://apply/neonpulse/$v/32/0/cutout/dot.hand.arrow", 'cutout', 'dot.hand.arrow', 'arrow,hand'),
    @("cursor-playground://apply/cheesecatanim/$v/32/30.120/cutout/dot", 'cutout', 'dot', 'hand'),
    @("cursor-playground://apply/cheesecatanim/$v/32/m30.120/dot.arrow.hand", '', 'dot.arrow.hand', 'arrow,hand')
)
foreach ($c in $cases) {
    if ($c[0] -cnotmatch $applyPattern) { "주소를 못 읽음: $($c[0])"; $fail = 1; continue }
    $shape = "$($Matches[5])"; $token = "$($Matches[6])"; $files = (Get-DotFiles $token) -join ','
    "$($c[0]) → 모양 '$shape' · 점 '$token' · 칸 '$files'"
    if ($shape -cne $c[1] -or $token -cne $c[2] -or $files -cne $c[3]) { "  ↑ 기대: 모양 '$($c[1])' · 점 '$($c[2])' · 칸 '$($c[3])'"; $fail = 1 }
}
foreach ($bad in "cursor-playground://apply/neonpulse/$v/32/0/dot.", "cursor-playground://apply/neonpulse/$v/32/0/dot/cutout") {
    if ($bad -cmatch $applyPattern) { "엉뚱한 주소를 읽어 버림: $bad"; $fail = 1 }
}
if ($null -ne (Get-DotFiles 'dot.arrow.nope')) { '모르는 칸이 든 점 토큰을 받아 버림'; $fail = 1 }
foreach ($t in @(@('', @()), @('dot', @('hand')), @('dot.arrow.hand', @('arrow', 'hand')))) {
    $got = Get-DotToken $t[1]
    if ($got -cne $t[0]) { "점 토큰을 잘못 만듦: $($t[1] -join ',') → '$got' (기대 '$($t[0])')"; $fail = 1 }
}
$sched = "cursor-playground://schedule/$v/7-neonpulse-0-dot.arrow.hand/22-electric-120-cutout-dot/9-flicker-0-cutout/23-flicker-0/8-cheesecatanim-0.120-dot/10-cheesecatanim-m120.240-dot"
if ($sched -cnotmatch $schedulePattern) { "예약 주소를 못 읽음: $sched"; $fail = 1 }

# 색조 토큰: 동물.커서 꼴은 커서 0 이어도 그대로 둔다(화살표는 그대로 두라는 뜻), 다 0 이면 원래 색
if ("cursor-playground://apply/cheesecatanim/$v/32/30.120" -cmatch $applyPattern -and $Matches[4] -cne '30.120') { "색조 토큰을 잘못 뗌: $($Matches[4])"; $fail = 1 }
foreach ($t in @(@('', ''), @('0', ''), @('120', '120'), @('30.0', '30.0'), @('0.0', ''), @('0.120', '0.120'), @('360', $null), @('30.360', $null), @('3a', $null), @('m30.120','m30.120'), @('m0.0',''), @('m30.0','m30.0'), @('m360.0',$null), @('m20',$null))) {
    $got = Get-HueToken $t[0]
    if ($got -cne $t[1]) { "색조 토큰을 잘못 다듬음: '$($t[0])' → '$got' (기대 '$($t[1])')"; $fail = 1 }
}
# 커서(파랑 홀수)만 칠하고 동물(짝수)은 돌리기. 반쯤 비친 흰 칸은 옆 동물을 따라 그대로. 기대값은 test_mac.js 의 페이지 식과 같다
foreach ($t in @(@(120, 120, '166,242,166,255,40,200,40,255,255,255,255,128'), @(0, 120, '166,242,166,255,40,40,200,255,255,255,255,128'))) {
    [byte[]]$px = 255, 255, 255, 255, 40, 40, 200, 255, 255, 255, 255, 128
    [CursorPlayground.Recolor]::Split($px, 12, 3, 1, $t[0], $t[1])
    if (($px -join ',') -cne $t[2]) { "동물 $($t[0])° 커서 $($t[1])° 가 $($px -join ',') (기대 $($t[2]))"; $fail = 1 }
}
# 둘레 두 칸에 불투명 칸이 없는 외딴 반투명 칸은 알파 끝 비트로 — 알파 129(홀수) 커서 · 128(짝수) 동물. BGRA 라 붉은 칸이 40,40,200
foreach ($t in @(@(0, 120, '166,242,166,255,0,0,0,0,0,0,0,0,40,200,40,129,40,40,200,128'), @(120, 0, '255,255,255,255,0,0,0,0,0,0,0,0,40,40,200,129,40,200,40,128'))) {
    [byte[]]$px = 255, 255, 255, 255, 0, 0, 0, 0, 0, 0, 0, 0, 40, 40, 200, 129, 40, 40, 200, 128
    [CursorPlayground.Recolor]::Split($px, 20, 5, 1, $t[0], $t[1])
    if (($px -join ',') -cne $t[2]) { "외딴 칸 동물 $($t[0])° 커서 $($t[1])° 가 $($px -join ',') (기대 $($t[2]))"; $fail = 1 }
}

# CTM1 exact independent source-color contract, including pure, mixed AA,
# hidden transparent RGB, alpha conservation, and achromatic endpoints.
[byte[]]$maskBase = 200,40,40,255,130,130,130,255,120,100,80,200,10,60,120,128,9,8,7,0,100,100,100,255
[byte[]]$maskAnimal = 200,40,40,255,0,0,0,0,180,80,50,120,10,60,120,128,0,0,0,0,100,100,100,255
[byte[]]$maskGlyph = 0,0,0,0,130,130,130,255,30,130,200,80,0,0,0,0,0,0,0,0,0,0,0,0
foreach ($t in @(
    @(0,0,'200,40,40,255,130,130,130,255,120,100,80,200,10,60,120,128,9,8,7,0,100,100,100,255'),
    @(120,0,'40,200,40,255,130,130,130,255,42,160,98,200,120,10,60,128,9,8,7,0,100,100,100,255'),
    @(0,120,'200,40,40,255,49,211,49,255,112,136,4,200,10,60,120,128,9,8,7,0,100,100,100,255'),
    @(120,240,'40,200,40,255,49,49,211,255,34,112,106,200,120,10,60,128,9,8,7,0,100,100,100,255')
)) {
    $got = [CursorPlayground.Recolor]::MaskedPixels($maskBase,$maskAnimal,$maskGlyph,$t[0],$t[1])
    if (($got -join ',') -cne $t[2]) { "CTM1 색조 수식 불일치 $($t[0]).$($t[1]) → $($got -join ',')"; $fail = 1 }
}
[byte[]]$badMaskAnimal = $maskAnimal.Clone()
$badMaskAnimal[3] = 254
try {
    [void][CursorPlayground.Recolor]::MaskedPixels($maskBase,$badMaskAnimal,$maskGlyph,120,0)
    'CTM1 잘못된 알파 통과'; $fail = 1
} catch { 'CTM1 알파 불일치 차단' }

function Bytes-Equal([byte[]]$a,[byte[]]$b) {
    return [Convert]::ToBase64String($a) -ceq [Convert]::ToBase64String($b)
}
function Bytes-Sha([byte[]]$data) {
    $h = [Security.Cryptography.SHA256]::Create()
    try { ([BitConverter]::ToString($h.ComputeHash($data))).Replace('-','').ToLowerInvariant() }
    finally { $h.Dispose() }
}
function Read-Part([byte[]]$data,[int]$start,[int]$length) {
    [byte[]]$out = New-Object byte[] $length
    [Buffer]::BlockCopy($data,$start,$out,0,$length)
    ,$out
}
# Read all CUR directory entries, preserves the original frame order and
# independently compares RIFF rate/seq/anih bytes with the frozen ANI.
function Read-MaskAniFrames([byte[]]$data) {
    $pos = 12; $frames = @(); $meta = @{}
    while ($pos -lt $data.Length) {
        $id = [Text.Encoding]::ASCII.GetString($data,$pos,4)
        $n = [BitConverter]::ToInt32($data,$pos+4); $start = $pos+8
        if ($id -eq 'LIST' -and [Text.Encoding]::ASCII.GetString($data,$start,4) -eq 'fram') {
            $p = $start+4; $end = $start+$n
            while ($p -lt $end) {
                if ([Text.Encoding]::ASCII.GetString($data,$p,4) -cne 'icon') { throw 'CTM1 icon 조각 오류' }
                $len = [BitConverter]::ToInt32($data,$p+4)
                [byte[]]$cur = Read-Part $data ($p+8) $len
                $entries = @()
                foreach ($j in 0,1) {
                    $e = 6+16*$j; $s = [int]$cur[$e]
                    $off = [BitConverter]::ToInt32($cur,$e+12);$size = [BitConverter]::ToInt32($cur,$e+8)
                    [byte[]]$png = Read-Part $cur $off $size
                    $entries += [pscustomobject]@{s=$s; hx=[BitConverter]::ToUInt16($cur,$e+4); hy=[BitConverter]::ToUInt16($cur,$e+6); rgba=[CursorPlayground.Recolor]::ReadMaskPng($png,$s)}
                }
                $frames += ,$entries
                $p += 8+$len+($len%2)
            }
        } else { $meta[$id] = [Convert]::ToBase64String((Read-Part $data $start $n)) }
        $pos = $start+$n+($n%2)
    }
    if ($frames.Count -ne 48) { throw 'CTM1 ANI frame count' }
    @{frames=$frames;meta=$meta}
}
function Read-CTMFixture([byte[]]$gz) {
    $ms = [IO.MemoryStream]::new($gz)
    $gs = [IO.Compression.GZipStream]::new($ms,[IO.Compression.CompressionMode]::Decompress)
    $out = [IO.MemoryStream]::new()
    try { $gs.CopyTo($out); ,$out.ToArray() } finally { $gs.Dispose();$ms.Dispose();$out.Dispose() }
}
# The production manifest/fixtures are generated from exact native provenance.
# Interim branch before the sidecars are present runs the synthetic tests only;
# once manifest exists every selected fixture is required (never skip a missing role).
$ctmManifestPath = Join-Path $PSScriptRoot 'cat-tint\manifest.json'
if (Test-Path $ctmManifestPath) {
    $ctmManifest = Get-Content $ctmManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $actualFixtures = @(
        @('russianbluecatanim','move'), @('whitecatanim','ibeam'),
        @('siamesecatanim','arrow'), @('siamesecatanim','ibeam'),
        @('munchkincatanim','busy'), @('munchkincatanim','wait'), @('whitecatanim','no'),
        @('cheesecatanim','ibeam'), @('blackcatanim','busy'), @('calicocatanim','hand'),
        @('tuxedocatanim','up'), @('mackerelcatanim','move'), @('norwegiancatanim','pin')
    )
    foreach ($pair in $actualFixtures) {
        $sid,$rid = $pair
        try {
            $rec = $ctmManifest.schemes.PSObject.Properties[$sid].Value.PSObject.Properties[$rid].Value
            [byte[]]$aniRaw = [IO.File]::ReadAllBytes((Join-Path $PSScriptRoot "dist\$sid\$rid.ani"))
            [byte[]]$ctm = [IO.File]::ReadAllBytes((Join-Path $PSScriptRoot "cat-tint\$sid\$rid.ctm.gz"))
            [byte[]]$raw = Read-CTMFixture $ctm
            if ($ctm.Length -ne $rec.gz_bytes -or $raw.Length -ne 2949160 -or (Bytes-Sha $aniRaw) -cne $rec.ani_sha256 -or (Bytes-Sha $ctm) -cne $rec.sidecar_sha256) { throw 'CTM1 fixture digest/extent' }
            $baseFrames = Read-MaskAniFrames $aniRaw
            [byte[]]$neutral = [CursorPlayground.Recolor]::MaskedAni($aniRaw,$ctm,$rec.ani_sha256,$rec.sidecar_sha256,'m0.0',$false)
            if (-not (Bytes-Equal $aniRaw $neutral)) { throw 'CTM1 neutral byte identity' }
            [byte[]]$animalOnly = [CursorPlayground.Recolor]::MaskedAni($aniRaw,$ctm,$rec.ani_sha256,$rec.sidecar_sha256,'m120.0',$false)
            if (-not (Bytes-Equal $aniRaw $animalOnly)) { throw 'CTM1 locked animal hue must be exact original' }
            [byte[]]$cursorOnly = [CursorPlayground.Recolor]::MaskedAni($aniRaw,$ctm,$rec.ani_sha256,$rec.sidecar_sha256,'m0.240',$false)
            [byte[]]$staleBoth = [CursorPlayground.Recolor]::MaskedAni($aniRaw,$ctm,$rec.ani_sha256,$rec.sidecar_sha256,'m120.240',$false)
            if (-not (Bytes-Equal $cursorOnly $staleBoth)) { throw 'CTM1 stale m token altered animal color' }
            foreach ($angle in @(@(120,0),@(0,240),@(120,240))) {
                $deg,$to = $angle
                [byte[]]$colored = [CursorPlayground.Recolor]::MaskedAni($aniRaw,$ctm,$rec.ani_sha256,$rec.sidecar_sha256,"m$deg.$to",$false)
                Test-Load $colored 'ani' "$sid/$rid CTM1 m$deg.$to"
                $frames = Read-MaskAniFrames $colored
                foreach ($key in $baseFrames.meta.Keys) {
                    if ($frames.meta[$key] -cne $baseFrames.meta[$key]) { throw "CTM1 RIFF metadata changed: $key" }
                }
                foreach ($f in 0..47) {
                    foreach ($j in 0,1) {
                        $native = $frames.frames[$f][$j];$old = $baseFrames.frames[$f][$j]
                        $s = $native.s; $n = 4*$s*$s; $block = 48*$n
                        $o = 40+$f*$n+$(if ($j -eq 1) {3*48*32*32*4} else {0})
                        [byte[]]$b = Read-Part $raw $o $n
                        [byte[]]$a = Read-Part $raw ($o+$block) $n
                        [byte[]]$g = Read-Part $raw ($o+2*$block) $n
                        if (-not (Bytes-Equal $old.rgba $b) -or $native.hx -ne $old.hx -or $native.hy -ne $old.hy -or $s -ne $old.s) { throw 'CTM1 baseline/hotspot/size' }
                        [byte[]]$expect = [CursorPlayground.Recolor]::MaskedPixels($b,$a,$g,0,$to)
                        if (-not (Bytes-Equal $native.rgba $expect)) { throw "CTM1 decoded pixels mismatch frame $f size $s" }
                    }
                }
            }
            [byte[]]$dotAni = [CursorPlayground.Recolor]::MaskedAni($aniRaw,$ctm,$rec.ani_sha256,$rec.sidecar_sha256,'m120.240',$true)
            Test-Load $dotAni 'ani' "$sid/$rid CTM1 dot"
            Test-Cur (First-Icon $dotAni) "$sid/$rid CTM1 dot after color" $true
            # Missing and corrupt, wrong manifest digest or wrong source ANI
            # never fall through to legacy parity heuristics.
            foreach ($bad in 'missing','corrupt','digest','binding') {
                $blob = [byte[]]$ctm.Clone();$as = $rec.ani_sha256;$cs = $rec.sidecar_sha256
                if ($bad -eq 'missing') { $blob = $null }
                elseif ($bad -eq 'corrupt') { $blob[0] = 0; $cs = Bytes-Sha $blob }
                elseif ($bad -eq 'digest') { $cs = '0'*64 }
                else { $as = '0'*64 }
                $rejected = $false
                try {[void][CursorPlayground.Recolor]::MaskedAni($aniRaw,$blob,$as,$cs,'m120.240',$false)} catch {$rejected = $true}
                if (-not $rejected) { throw "CTM1 invalid $bad accepted" }
            }
            "$sid/$rid CTM1 96 pixels × 3 hues, exact neutral/alpha & RIFF, reject invalid: PASS"
        } catch {"$sid/$rid CTM1 검사 실패: $($_.Exception.Message)";$fail = 1}
    }
} elseif ($env:CURSOR_PLAYGROUND_REQUIRE_CTM) { 'CTM1 production fixture manifest missing';$fail = 1 }
else { 'CTM1 native fixtures not present; synthetic tests only (interim branch)' }


# 점을 끄고 색조만 돌린 길도 그대로 돈다
Test-Load ([CursorPlayground.Recolor]::Cur($cur, 120, $false)) 'cur' 'neonpulse 색조120'
Test-Cur ([CursorPlayground.Recolor]::Cur($cur, 120, $false)) 'neonpulse 색조120' $false
if ($fail) { '클릭 점 검사 실패' } else { '클릭 점 검사 통과' }
exit $fail

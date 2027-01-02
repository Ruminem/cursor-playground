# SPDX-License-Identifier: Apache-2.0
# Windows-only isolated migration regression. No registry, cursor, scheduler,
# or user settings are accessed or changed: real legacy Update-Self is exercised
# against an empty loopback schemes list, then actual new routing is exercised
# with explicit fixture-only interception of the side-effecting functions.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$oldCommit = 'eb434223cbc94f4080411c29a0b5dde9f9eb7c25'
$oldBlob = 'b3e875c8f40d06a012d880ceb3fa78daa1dc4653'
$repo = Split-Path $PSScriptRoot -Parent
$current = Join-Path $PSScriptRoot 'handler.ps1'
$work = Join-Path $env:TEMP ('cp-ctm-migration-' + [Guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $work
$job = $null
$envNames = 'LOCALAPPDATA','CURSOR_PLAYGROUND_BASE','CURSOR_PLAYGROUND_NO_POPUP','CURSOR_PLAYGROUND_RETRY','CP_CTM_TEST_TRACE'
$saved = @{}
foreach ($key in $envNames) { $saved[$key] = [Environment]::GetEnvironmentVariable($key,'Process') }
function Assert([bool]$ok,[string]$message) { if (-not $ok) { throw $message } }
function Invoke-Handler([string]$path,[string[]]$arguments) {
    $lines = & "$PSHOME\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File $path @arguments *>&1
    Assert ($LASTEXITCODE -eq 0) "handler subprocess failed: $($lines | Out-String)"
    $lines | Out-String
}
function Export-ExactGitBlob([string]$spec,[string]$out) {
    # PowerShell 5.1 > rewrites text as UTF-16. Copy Git stdout as raw bytes.
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = (Get-Command git.exe).Source
    $info.Arguments = "show $spec"
    $info.WorkingDirectory = $repo
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.CreateNoWindow = $true
    $proc = [Diagnostics.Process]::Start($info)
    $file = [IO.File]::Create($out)
    try { $proc.StandardOutput.BaseStream.CopyTo($file) }
    finally { $file.Dispose() }
    $err = $proc.StandardError.ReadToEnd(); $proc.WaitForExit()
    try { Assert ($proc.ExitCode -eq 0) "git show failed: $err" }
    finally { $proc.Dispose() }
}
try {
    # Fetch exactly the old immutable commit only if the shallow runner lacks it.
    & git -C $repo rev-parse --verify --quiet "$oldCommit^{commit}" | Out-Null
    if ($LASTEXITCODE -ne 0) {
        & git -C $repo fetch --no-tags --depth=1 origin $oldCommit
        Assert ($LASTEXITCODE -eq 0) 'Unable to fetch exact prior handler commit'
    }
    $env:LOCALAPPDATA = Join-Path $work 'LocalAppData'
    $install = Join-Path $env:LOCALAPPDATA 'cursor-playground'
    $null = New-Item -ItemType Directory -Path $install -Force
    $installed = Join-Path $install 'handler.ps1'
    Export-ExactGitBlob "${oldCommit}:win-cursor/handler.ps1" $installed
    $blob = (& git -C $repo hash-object --no-filters $installed).Trim()
    Assert ($blob -ceq $oldBlob) "Old installed handler blob mismatch: $blob"
    Assert ((Get-FileHash $installed).Hash -cne (Get-FileHash $current).Hash) 'Expected distinct old/current handler'
    $env:CURSOR_PLAYGROUND_NO_POPUP = '1'
    Remove-Item Env:CURSOR_PLAYGROUND_RETRY -ErrorAction SilentlyContinue

    # A loopback-only TCP listener, no HTTP.sys reservation, no firewall rule.
    # It serves the exact current handler bytes and an empty scheme list.
    # The latter keeps the real re-invoked current handler before all side effects.
    $ready = Join-Path $work 'ready.txt'
    $requests = Join-Path $work 'requests.log'
    $job = Start-Job -ArgumentList $current,$ready,$requests -ScriptBlock {
        param($handler,$readyFile,$log)
        $ErrorActionPreference = 'Stop'
        $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
        $listener.Start()
        try {
            [IO.File]::WriteAllText($readyFile,([string]$listener.LocalEndpoint.Port))
            while ($true) {
                $client = $listener.AcceptTcpClient()
                try {
                    $client.ReceiveTimeout = 5000
                    $client.SendTimeout = 5000
                    $stream = $client.GetStream()
                    $reader = [IO.StreamReader]::new($stream,[Text.Encoding]::ASCII,$false,1024,$true)
                    try {
                        $line = $reader.ReadLine()
                        if (-not $line) { continue }
                        do { $hdr = $reader.ReadLine() } while ($null -ne $hdr -and $hdr -ne '')
                        $parts = $line.Split(' ')
                        if ($parts.Count -lt 2) { continue }
                        $route = $parts[1]
                        [IO.File]::AppendAllText($log,$route+[Environment]::NewLine)
                        $status = '200 OK'
                        if ($route -ceq '/handler.ps1') { [byte[]]$bytes = [IO.File]::ReadAllBytes($handler) }
                        elseif ($route -ceq '/schemes.json' -or $route -ceq '/shapes.json') { [byte[]]$bytes = [Text.Encoding]::UTF8.GetBytes('[]') }
                        else { $status = '404 Not Found'; [byte[]]$bytes = @() }
                        $head = "HTTP/1.1 $status`r`nContent-Length: $($bytes.Length)`r`nContent-Type: application/octet-stream`r`nConnection: close`r`n`r`n"
                        [byte[]]$header = [Text.Encoding]::ASCII.GetBytes($head)
                        $stream.Write($header,0,$header.Length)
                        if ($bytes.Length) { $stream.Write($bytes,0,$bytes.Length) }
                        $stream.Flush()
                    } finally { $reader.Dispose() }
                } finally { $client.Dispose() }
            }
        } finally { $listener.Stop() }
    }
    for ($i=0; $i -lt 100 -and -not (Test-Path $ready); $i++) {
        if ($job.State -eq 'Failed') { throw (Receive-Job $job | Out-String) }
        Start-Sleep -Milliseconds 100
    }
    Assert (Test-Path $ready) 'Loopback mock HTTP did not start'
    $port = [int](Get-Content $ready -Raw)
    $env:CURSOR_PLAYGROUND_BASE = "http://127.0.0.1:$port"
    $visit = 'a1b2c3d4e5f60789'
    # A shape argument is intentionally included to prove the current apply
    # grammar split and re-invocation; only the updated handler asks for both lists.
    $url = "cursor-playground://apply/cheesecatanim/$visit/64/m120.240/cutout/dot.arrow.hand"
    $oldOutput = Invoke-Handler $installed @('-Url',$url)
    Assert ((Get-FileHash $installed).Hash -ceq (Get-FileHash $current).Hash) 'Legacy Update-Self did not replace installed handler with exact current bytes'
    $routes = @(Get-Content $requests)
    Assert (@($routes | Where-Object { $_ -ceq '/handler.ps1' }).Count -eq 1) 'Old handler did not fetch current handler exactly once'
    Assert (@($routes | Where-Object { $_ -ceq '/schemes.json' }).Count -eq 1) 'Current child did not parse same m URL and request schemes'
    ## Shapes is an asynchronous prefetch. With the intentionally empty schemes
    # list the child can exit before it reaches the listener; route semantics
    # including the shape are asserted by the controlled harness below.
    Assert (@($routes | Where-Object { $_ -ceq '/shapes.json' }).Count -le 1) 'Unexpected repeated shapes fetch'
    Assert ($oldOutput -match 'cheesecatanim') "Updated child did not return expected fixture unknown scheme: $oldOutput"
    Assert (-not (Test-Path (Join-Path $install 'backup-visit.json'))) 'Unexpected real apply/backup path'
    Assert (-not (Test-Path (Join-Path $install 'backup-initial.json'))) 'Unexpected actual registry backup'
    Assert (-not (Test-Path (Join-Path $install 'handler.new.ps1'))) 'Temporary update file was not cleaned'
    'Legacy m-URL → exact self-update → same URL parsed by current handler: PASS'

    # Exact current script text, with a fixture-only definition block inserted
    # immediately before its real entrypoint. All URL/shape/hue parsing,
    # Get-Scheme, Get-Shape, scheduled -Apply and schedule branching remain real.
    # The functions that could touch the OS/registry or network are intercepted.
    $source = [IO.File]::ReadAllText($current)
    $needle = '# 주소로 불렸는데 다른 인자가 섞여 있으면'
    $at = $source.IndexOf($needle,[StringComparison]::Ordinal)
    Assert ($at -ge 0) 'Current entrypoint guard not found'
    $mock = @'
function Trace-Fake($record) {
    $json = $record | ConvertTo-Json -Depth 8 -Compress
    [IO.File]::AppendAllText($env:CP_CTM_TEST_TRACE,$json+[Environment]::NewLine)
}
function Request-List($file) { }
function Get-List($file) {
    if ($file -ceq 'schemes.json') {
        @(
            [pscustomobject]@{id='cheesecatanim';name='Cheese';category='냥이 · 애니';animated=$true;extra_shapes=@()},
            [pscustomobject]@{id='shibapic';name='Dog';category='댕댕이 · 애니';animated=$true;extra_shapes=@()}
        )
    } elseif ($file -ceq 'shapes.json') {
        @([pscustomobject]@{id='classic';name='Classic'},[pscustomobject]@{id='cutout';name='Cutout'})
    } else { throw 'Unexpected list' }
}
function Save-VisitBackup($visit) { Trace-Fake @{op='backup';visit=$visit} }
function Set-Size([int]$size) { Trace-Fake @{op='size';size=$size} }
function Set-Scheme($id,$name,$ext,[string]$hue,$shape,$dots) {
    Trace-Fake @{op='apply';id=$id;name=$name;ext=$ext;hue=$hue;shape=[string]$shape;dots=@($dots)}
}
function Notify($text,[switch]$IsError) { Trace-Fake @{op='notify';error=[bool]$IsError;text=$text} }
function Set-Schedule($slots) { Trace-Fake @{op='schedule';slots=@($slots)} }
function Get-Schedule { @() }
function Update-Self($url) { Trace-Fake @{op='unexpected-update';url=$url}; return $false }
'@
    $mockPath = Join-Path $work 'mock-current.ps1'
    [IO.File]::WriteAllText($mockPath,$source.Insert($at,$mock+[Environment]::NewLine),[Text.UTF8Encoding]::new($true))
    $env:CP_CTM_TEST_TRACE = Join-Path $work 'trace.jsonl'
    # No loopback use for fixture-only routing, and no fallback to production.
    function Invoke-Mock([string[]]$argsForHandler) {
        if (Test-Path $env:CP_CTM_TEST_TRACE) { Remove-Item $env:CP_CTM_TEST_TRACE -Force }
        $null = Invoke-Handler $mockPath $argsForHandler
        $trace = @(Get-Content $env:CP_CTM_TEST_TRACE | ForEach-Object { $_ | ConvertFrom-Json })
        Assert (-not ($trace | Where-Object {$_.op -eq 'unexpected-update'})) 'Unexpected parser rejection and self-update'
        ,$trace
    }
    $trace = Invoke-Mock @('-Url',$url)
    $applied = @($trace | Where-Object {$_.op -eq 'apply'})
    Assert ($applied.Count -eq 1 -and $applied[0].id -ceq 'cheesecatanim' -and $applied[0].hue -ceq 'm0.240' -and
        $applied[0].shape -ceq '' -and $applied[0].ext -ceq 'ani' -and ($applied[0].dots -join ',') -ceq 'arrow,hand') 'New m hue route did not retain exact hue/dots and suppress cat shape'
    Assert (($trace | Where-Object {$_.op -eq 'size'}).size -eq 64) 'New size not routed'
    Assert ((($trace | Where-Object {$_.op -ne 'notify'} | ForEach-Object {$_.op}) -join ',') -ceq 'backup,apply,size') 'Masked apply must finish before size change'

    $legacy = "cursor-playground://apply/cheesecatanim/$visit/32/120.240/cutout/dot"
    $a = @((Invoke-Mock @('-Url',$legacy)) | Where-Object {$_.op -eq 'apply'})
    Assert ($a.Count -eq 1 -and $a[0].hue -ceq '' -and $a[0].shape -ceq '' -and ($a[0].dots -join ',') -ceq 'hand') 'Legacy cat URL did not preserve original color and shape'
    $a = @((Invoke-Mock @('-Apply','cheesecatanim','-Hue','120.240','-Shape','cutout','-Dot')) | Where-Object {$_.op -eq 'apply'})
    Assert ($a.Count -eq 1 -and $a[0].hue -ceq '' -and $a[0].shape -ceq '' -and ($a[0].dots -join ',') -ceq 'hand') 'Legacy scheduled cat -Apply did not preserve original'
    $a = @((Invoke-Mock @('-Apply','cheesecatanim','-Hue','m120.240','-Shape','cutout','-DotSlots','arrow.hand')) | Where-Object {$_.op -eq 'apply'})
    Assert ($a.Count -eq 1 -and $a[0].hue -ceq 'm0.240' -and $a[0].shape -ceq '' -and ($a[0].dots -join ',') -ceq 'arrow,hand') 'New scheduled cat -Apply did not retain mask route'
    $a = @((Invoke-Mock @('-Url',"cursor-playground://apply/cheesecatanim/$visit/32/m120.0")) | Where-Object {$_.op -eq 'apply'})
    Assert ($a.Count -eq 1 -and $a[0].hue -ceq '') 'Animal-only masked URL must preserve original cat'
    $a = @((Invoke-Mock @('-Apply','cheesecatanim','-Hue','m120.0')) | Where-Object {$_.op -eq 'apply'})
    Assert ($a.Count -eq 1 -and $a[0].hue -ceq '') 'Animal-only masked scheduled -Apply must preserve original cat'
    $a = @((Invoke-Mock @('-Url',"cursor-playground://apply/shibapic/$visit/32/120.240/cutout/dot")) | Where-Object {$_.op -eq 'apply'})
    Assert ($a.Count -eq 1 -and $a[0].hue -ceq '120.240' -and $a[0].shape -ceq 'cutout') 'Non-cat URL color/shape regressed'
    $a = @((Invoke-Mock @('-Apply','shibapic','-Hue','120.240','-Shape','cutout')) | Where-Object {$_.op -eq 'apply'})
    Assert ($a.Count -eq 1 -and $a[0].hue -ceq '120.240' -and $a[0].shape -ceq 'cutout') 'Non-cat scheduled apply regressed'
    $trace = Invoke-Mock @('-Url',"cursor-playground://apply/shibapic/$visit/32/m120.240/cutout/dot")
    Assert (-not ($trace | Where-Object {$_.op -eq 'apply' -or $_.op -eq 'backup' -or $_.op -eq 'size'})) 'Non-cat accepted mask protocol'
    $trace = Invoke-Mock @('-Url',"cursor-playground://schedule/$visit/7-cheesecatanim-120.240-cutout-dot/8-cheesecatanim-m120.240-dot.arrow.hand/9-shibapic-120.240-cutout")
    $plan = @($trace | Where-Object {$_.op -eq 'schedule'})
    Assert ($plan.Count -eq 1 -and $plan[0].slots.Count -eq 3) 'Schedule route failed'
    Assert ($plan[0].slots[0].Hue -ceq '' -and -not $plan[0].slots[0].Shape -and $plan[0].slots[1].Hue -ceq 'm0.240' -and $plan[0].slots[2].Hue -ceq '120.240' -and $plan[0].slots[2].Shape -ceq 'cutout') 'Schedule mask vs legacy routing mismatch'
    'Mocked real routing: old URL, old and new -Apply, new m URL, non-cat and schedule: PASS'
} finally {
    if ($job) { Stop-Job $job -ErrorAction SilentlyContinue; Remove-Job $job -Force -ErrorAction SilentlyContinue }
    foreach ($key in $envNames) { [Environment]::SetEnvironmentVariable($key,$saved[$key],'Process') }
    Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
}

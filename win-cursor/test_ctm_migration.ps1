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
    # Real installed-handler subprocess only. Capture stdout/stderr even on
    # apparent success, and bound its run (the fixture server is loopback).
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = "$PSHOME\powershell.exe"
    $quoted = foreach ($arg in (@($path) + $arguments)) {
        Assert ($arg -notmatch '"') 'Unexpected quote in test subprocess argument'
        '"' + $arg + '"'
    }
    $info.Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File ' + ($quoted -join ' ')
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.CreateNoWindow = $true
    $proc = [Diagnostics.Process]::Start($info)
    try {
        $stdout = $proc.StandardOutput.ReadToEndAsync()
        $stderr = $proc.StandardError.ReadToEndAsync()
        if (-not $proc.WaitForExit(60000)) { $proc.Kill(); throw 'Legacy migration subprocess exceeded 60 seconds' }
        $lines = $stdout.GetAwaiter().GetResult() + $stderr.GetAwaiter().GetResult()
        Assert ($proc.ExitCode -eq 0) "handler subprocess failed: $lines"
        $lines
    } finally { $proc.Dispose() }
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
                # Avoid blocking Stop-Job on a listener with no pending connection.
                if (-not $listener.Pending()) { Start-Sleep -Milliseconds 30; continue }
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

    # Run the exact current entrypoint in a deterministic same-scope scriptblock.
    # Replace side-effecting function definitions by AST extent, rather than
    # appending shadowing definitions to an independent powershell subprocess.
    # All routing and validation statements remain the original bytes/text.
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
# No actual HTTP, registry, cursor, filesystem installation, scheduler or
# native execution is permitted in the mock, even if a new route regresses.
function Get-Http { throw 'Unexpected real HTTP in migration mock' }
function Start-Get { throw 'Unexpected real HTTP in migration mock' }
function Receive-Bytes { throw 'Unexpected real HTTP in migration mock' }
function Start-BoundedGet { throw 'Unexpected real HTTP in migration mock' }
function Receive-BoundedBytes { throw 'Unexpected real HTTP in migration mock' }
function Get-CatTintManifest { throw 'Unexpected real CTM1 HTTP in migration mock' }
function Initialize-CSharp { throw 'Unexpected native compilation in migration mock' }
function Update-Cursors { throw 'Unexpected real cursor update in migration mock' }
function Set-SystemCursorSize { throw 'Unexpected real cursor size in migration mock' }
function Save-State { throw 'Unexpected real registry backup in migration mock' }
function Read-State { throw 'Unexpected real state read in migration mock' }
function Restore-State { throw 'Unexpected real registry restore in migration mock' }
function Install-Scheme { throw 'Unexpected real installation in migration mock' }
function Get-OurSchemes { throw 'Unexpected real registry read in migration mock' }
function Remove-UnusedSchemes { throw 'Unexpected real installation removal in migration mock' }
function Reset-ToDefault { throw 'Unexpected real registry reset in migration mock' }
function Get-StatusText { throw 'Unexpected real registry read in migration mock' }
function Clear-Schedule { throw 'Unexpected real scheduler in migration mock' }
function New-Item { throw 'Unexpected real item creation in migration mock' }
function New-ItemProperty { throw 'Unexpected real registry write in migration mock' }
function Set-ItemProperty { throw 'Unexpected real registry write in migration mock' }
function Remove-ItemProperty { throw 'Unexpected real registry deletion in migration mock' }
function Remove-Item { throw 'Unexpected real item removal in migration mock' }
function Get-Item { throw 'Unexpected real registry access in migration mock' }
function Get-ItemProperty { throw 'Unexpected real registry access in migration mock' }
function Start-Process { throw 'Unexpected real process execution in migration mock' }
function Register-ScheduledTask { throw 'Unexpected real scheduler in migration mock' }
function Unregister-ScheduledTask { throw 'Unexpected real scheduler in migration mock' }
function Get-ScheduledTask { throw 'Unexpected real scheduler in migration mock' }
function Add-Type { throw 'Unexpected real native compilation in migration mock' }
'@
    $tokens = $null; $parseErrors = $null
    $sourceAst = [System.Management.Automation.Language.Parser]::ParseInput($source,[ref]$tokens,[ref]$parseErrors)
    Assert ($parseErrors.Count -eq 0) "Current handler parser errors: $($parseErrors | Out-String)"
    $mockAst = [System.Management.Automation.Language.Parser]::ParseInput($mock,[ref]$tokens,[ref]$parseErrors)
    Assert ($parseErrors.Count -eq 0) "Mock parser errors: $($parseErrors | Out-String)"
    $replacements = @{}
    foreach ($fn in $mockAst.EndBlock.Statements) {
        Assert ($fn -is [System.Management.Automation.Language.FunctionDefinitionAst]) 'Mock must contain function definitions only'
        $replacements[$fn.Name] = $fn.Extent.Text
    }
    $sourceFunctions = @($sourceAst.EndBlock.Statements | Where-Object { $_ -is [System.Management.Automation.Language.FunctionDefinitionAst] })
    foreach ($name in 'Request-List','Get-List','Save-VisitBackup','Set-Size','Set-Scheme','Notify','Set-Schedule','Get-Schedule','Update-Self') {
        Assert (@($sourceFunctions | Where-Object {$_.Name -ceq $name}).Count -eq 1) "Expected exactly one real function: $name"
    }
    $modified = $source
    foreach ($fn in ($sourceFunctions | Sort-Object {$_.Extent.StartOffset} -Descending)) {
        if ($replacements.ContainsKey($fn.Name)) {
            $start = $fn.Extent.StartOffset; $length = $fn.Extent.EndOffset - $start
            $modified = $modified.Remove($start,$length).Insert($start,$replacements[$fn.Name])
            [void]$replacements.Remove($fn.Name)
        }
    }
    # Inject only new helper/OS guard functions; original function definitions
    # have already been replaced in-place. Mandatory entry trace prevents a
    # missing or silently skipped mock path from passing.
    $at = $modified.IndexOf($needle,[StringComparison]::Ordinal)
    Assert ($at -ge 0) 'Current entrypoint disappeared during AST replacement'
    $guardCode = @'
foreach ($fn in 'Save-VisitBackup','Set-Size','Set-Scheme','Notify','Set-Schedule','Update-Self') {
    if ((Get-Command $fn -CommandType Function).Definition -notmatch 'Trace-Fake') {
        throw "Migration mock guard failed: $fn"
    }
}
if ((Get-Command Get-List -CommandType Function).Definition -notmatch 'schemes.json' -or
    (Get-Command Get-Http -CommandType Function).Definition -notmatch 'Unexpected real HTTP' -or
    (Get-Command Install-Scheme -CommandType Function).Definition -notmatch 'Unexpected real installation') {
    throw 'Migration mock network/installation guard failed'
}
Trace-Fake @{op='fixture-entry'}
'@
    $guards = ($replacements.Values -join [Environment]::NewLine) + [Environment]::NewLine + $guardCode + [Environment]::NewLine
    $modified = $modified.Insert($at,$guards)
    $mockBlock = [ScriptBlock]::Create($modified)
    $env:CP_CTM_TEST_TRACE = Join-Path $work 'trace.jsonl'
    # No production/loopback HTTP is needed for fixture routing. Named
    # splatting binds the original [CmdletBinding] param block exactly (array
    # splatting into a scriptblock would be positional and unsafe).
    $env:CURSOR_PLAYGROUND_BASE = 'http://127.0.0.1:1'
    function Invoke-Mock([string[]]$argsForHandler,[switch]$AllowSilentReject) {
        if (Test-Path $env:CP_CTM_TEST_TRACE) { Remove-Item $env:CP_CTM_TEST_TRACE -Force }
        $named = @{}
        for ($i=0; $i -lt $argsForHandler.Count; $i++) {
            $name = $argsForHandler[$i].TrimStart('-')
            Assert (@('Url','Apply','Hue','Shape','Dot','DotSlots') -ccontains $name) "Unexpected mock parameter: $name"
            if ($name -ceq 'Dot') { $named[$name] = $true }
            else { $i++; Assert ($i -lt $argsForHandler.Count) "Missing mock argument: $name"; $named[$name] = $argsForHandler[$i] }
        }
        $output = & $mockBlock @named *>&1 | Out-String
        Assert (Test-Path $env:CP_CTM_TEST_TRACE) "Mock produced no trace. Args: $($argsForHandler -join ' '); raw output: $output"
        $trace = @(Get-Content $env:CP_CTM_TEST_TRACE -Encoding UTF8 | ForEach-Object { $_ | ConvertFrom-Json })
        Assert (($trace.Count -ge 2 -or $AllowSilentReject) -and $trace.Count -ge 1 -and $trace[0].op -ceq 'fixture-entry') "Mock never reached real entrypoint. Raw output: $output"
        $trace = @($trace | Where-Object {$_.op -cne 'fixture-entry'})
        Assert (-not ($trace | Where-Object {$_.op -eq 'unexpected-update'})) "Unexpected parser rejection and self-update. Raw output: $output"
        Write-Host "Fixture $($argsForHandler -join ' '): $($trace | ConvertTo-Json -Depth 8 -Compress)"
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
    Assert ($a.Count -eq 1 -and $a[0].hue -ceq '' -and $a[0].dots.Count -eq 0) 'Animal-only masked scheduled -Apply without dots must preserve original cat'
    $a = @((Invoke-Mock @('-Url',"cursor-playground://apply/shibapic/$visit/32/120.240/cutout/dot")) | Where-Object {$_.op -eq 'apply'})
    Assert ($a.Count -eq 1 -and $a[0].hue -ceq '120.240' -and $a[0].shape -ceq 'cutout') 'Non-cat URL color/shape regressed'
    $a = @((Invoke-Mock @('-Apply','shibapic','-Hue','120.240','-Shape','cutout')) | Where-Object {$_.op -eq 'apply'})
    Assert ($a.Count -eq 1 -and $a[0].hue -ceq '120.240' -and $a[0].shape -ceq 'cutout' -and $a[0].dots.Count -eq 0) 'Non-cat scheduled no-dot apply regressed'
    $trace = Invoke-Mock @('-Url',"cursor-playground://apply/shibapic/$visit/32/m120.240/cutout/dot")
    Assert (-not ($trace | Where-Object {$_.op -eq 'apply' -or $_.op -eq 'backup' -or $_.op -eq 'size'})) 'Non-cat accepted mask protocol'
    Assert (@($trace | Where-Object {$_.op -ceq 'notify' -and $_.error}).Count -eq 1) 'Non-cat m URL must report rejection'
    $trace = Invoke-Mock @('-Url',"cursor-playground://apply/shibapic/$visit/32/m0.0")
    Assert (-not ($trace | Where-Object {$_.op -in @('apply','backup','size')})) 'Non-cat accepted neutral mask protocol'
    # Invalid scheduled direct invocations intentionally return silently.
    $trace = Invoke-Mock @('-Apply','shibapic','-Hue','m120.240') -AllowSilentReject
    Assert ($trace.Count -eq 0) 'Non-cat scheduled -Apply accepted mask protocol'
    $trace = Invoke-Mock @('-Apply','cheesecatanim','-Hue','m360.0') -AllowSilentReject
    Assert ($trace.Count -eq 0) 'Cat scheduled -Apply accepted out-of-range mask hue'
    $trace = Invoke-Mock @('-Url',"cursor-playground://schedule/$visit/7-cheesecatanim-m0.240/8-shibapic-m120.240")
    Assert (-not ($trace | Where-Object {$_.op -eq 'schedule'})) 'Invalid mixed schedule partially applied'
    Assert (@($trace | Where-Object {$_.op -ceq 'notify' -and $_.error}).Count -eq 1) 'Non-cat m schedule must report rejection'
    $trace = Invoke-Mock @('-Url',"cursor-playground://schedule/$visit/7-cheesecatanim-120.240-cutout-dot/8-cheesecatanim-m120.240-dot.arrow.hand/9-shibapic-120.240-cutout")
    $plan = @($trace | Where-Object {$_.op -eq 'schedule'})
    Assert ($plan.Count -eq 1 -and $plan[0].slots.Count -eq 3) 'Schedule route failed'
    Assert ($plan[0].slots[0].Hue -ceq '' -and $plan[0].slots[0].Shape -ceq '' -and ($plan[0].slots[0].Dots -join ',') -ceq 'hand' -and $plan[0].slots[1].Hue -ceq 'm0.240' -and $plan[0].slots[1].Shape -ceq '' -and ($plan[0].slots[1].Dots -join ',') -ceq 'arrow,hand' -and $plan[0].slots[2].Hue -ceq '120.240' -and $plan[0].slots[2].Shape -ceq 'cutout' -and $plan[0].slots[2].Dots.Count -eq 0) 'Schedule mask vs legacy routing mismatch'
    'Mocked real routing: old URL, old and new -Apply, new m URL, non-cat and schedule: PASS'
} finally {
    if ($job) { Stop-Job $job -ErrorAction SilentlyContinue; Remove-Job $job -Force -ErrorAction SilentlyContinue }
    foreach ($key in $envNames) { [Environment]::SetEnvironmentVariable($key,$saved[$key],'Process') }
    Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
}

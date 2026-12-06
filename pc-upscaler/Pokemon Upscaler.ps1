# Pokémon Upscaler - runs on the gaming PC (RTX 5080) for Rip Station's Pokémon Queue.
# It asks Rip Station on the NAS for the next Pokémon DVD episode, copies it from TV Shows, upscales it to 1080p
# (deinterlace with ffmpeg, Real-ESRGAN on the graphics card with Video2X, sound and subtitles copied as they are) and
# writes the result to TV Shows\.upscale. Rip Station files it next to the DVD episode. The DVD file is never changed.
# Settings are in config.json next to this file. Started at sign-in by the scheduled task "Pokemon Upscaler"
# (Install.cmd) with no window (conhost --headless), so it can't be closed by accident. Maintained in the Rip Station repo (Gitriks-Dev/rip-station, folder pc-upscaler).
# 'Self test.cmd' runs it with -SelfTest: a made-up 30-second DVD clip goes through the same steps, nothing is sent.
# With "atOnce": 2 in config.json it works on two episodes at the same time: this copy (slot 1) starts a second copy
# with -Slot 2. Each copy asks Rip Station for its own episode.
param([switch]$SelfTest, [int]$Slot = 1)
$ErrorActionPreference = 'Stop'
$Version = '1.4.0'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Me = $MyInvocation.MyCommand.Path
$MyStamp = (Get-Item -LiteralPath $Me).LastWriteTimeUtc       # a newer script file = restart when idle
try { $Host.UI.RawUI.WindowTitle = 'Pokémon Upscaler' + $(if ($Slot -gt 1) { " ($Slot)" } else { '' }) } catch {}

# ---------- one copy per slot ----------
function SlotMutexName($n) { if ($n -le 1) { 'Global\PokemonUpscaler' } else { "Global\PokemonUpscaler-$n" } }
$created = $false
$mutex = New-Object System.Threading.Mutex($true, (SlotMutexName $Slot), [ref]$created)
if (-not $created -and -not $SelfTest) { Write-Host 'The Pokémon Upscaler is already running.'; Start-Sleep 5; exit }
function SlotRunning($n) { $m = $null; if ([System.Threading.Mutex]::TryOpenExisting((SlotMutexName $n), [ref]$m)) { $m.Dispose(); return $true }; return $false }

# ---------- settings ----------
$cfgFile = Join-Path $Here 'config.json'
$C = Get-Content -Raw -Encoding UTF8 $cfgFile | ConvertFrom-Json
function Opt($name, $default) { if ($C.PSObject.Properties[$name] -and $null -ne $C.$name -and "$($C.$name)" -ne '') { return $C.$name } return $default }
$RS       = (Opt 'ripstation' 'http://nas.local:8765').TrimEnd('/')
$TvRoot   = Opt 'tvRoot' 'Z:\'
$Work     = Opt 'work' (Join-Path $Here 'work')
$Model    = Opt 'model' 'realesr-animevideov3'
$Deint    = Opt 'deinterlace' 'bwdif=mode=send_frame:parity=auto:deint=interlaced'
$Encoder  = Opt 'encoder' 'hevc_nvenc'
$Quality  = [int](Opt 'quality' 18)
$Gpu      = [int](Opt 'gpu' 0)                                   # which graphics card nvidia-smi reports on
$AtOnce   = [Math]::Max(1, [Math]::Min(4, [int](Opt 'atOnce' 2)))  # episodes at once until Rip Station says (its Upscaler page setting wins)
$Ivtc     = [bool](Opt 'ivtc' $true)                             # undo the DVD's 3:2 pulldown (back to 23.976 fps)
$Engine   = Opt 'engine' 'tensorrt'                              # tensorrt (VapourSynth + vs-mlrt) or video2x
$VsDir    = Join-Path $Here 'tools\vs'                           # portable VapourSynth with the TensorRT plugin
$VsPipe   = Join-Path $VsDir 'Lib\site-packages\vapoursynth\vspipe.exe'
$TrtOff   = $false                                               # set when TensorRT can't run on this PC
$PcName   = Opt 'name' $env:COMPUTERNAME
$Ffmpeg   = Join-Path $Here 'tools\ffmpeg\bin\ffmpeg.exe'
$Ffprobe  = Join-Path $Here 'tools\ffmpeg\bin\ffprobe.exe'
$V2x      = Join-Path $Here 'tools\video2x\video2x.exe'
$KeyFile  = Join-Path $Here 'key.txt'
$LogDir   = Join-Path $Here 'logs'
New-Item -ItemType Directory -Force -Path $Work, $LogDir | Out-Null

function Log($msg) {
    $line = '{0}  {1}{2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $(if ($Slot -gt 1) { "[$Slot] " } else { '' }), $msg
    Write-Host $line
    $file = Join-Path $LogDir ('upscaler-{0}.log' -f (Get-Date -Format 'yyyy-MM'))
    for ($i = 0; $i -lt 5; $i++) {                       # the other slot may be writing to the same log
        try { Add-Content -Encoding UTF8 -Path $file -Value $line; return } catch { Start-Sleep -Milliseconds 200 }
    }
}

function Restart-IfUpdated {
    # Called only between episodes: when a new version of this script was copied in, start it and stop this copy.
    # Slot 1 starts the new slot 1 (which starts the other slots again); the other slots just stop.
    try { $now = (Get-Item -LiteralPath $Me).LastWriteTimeUtc } catch { return }
    if ($now -eq $MyStamp) { return }
    if ($Slot -ne 1) { Log 'A new version of the upscaler was installed. This copy stops (slot 1 starts it again).'; exit }
    Log 'A new version of the upscaler was installed. Restarting it.'
    try { $mutex.ReleaseMutex(); $mutex.Dispose() } catch {}
    $ps = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    Start-Process -FilePath "$env:SystemRoot\System32\conhost.exe" -ArgumentList ('--headless "' + $ps + '" -NoProfile -ExecutionPolicy Bypass -File "' + $Me + '"') -WorkingDirectory $Here
    exit
}

function Start-OtherSlots {
    # Slot 1 starts the other copies (no window, like the sign-in shortcut) when they aren't running
    if ($Slot -ne 1 -or $SelfTest) { return }
    $want = if ($script:ServerAtOnce) { $script:ServerAtOnce } else { $AtOnce }
    for ($n = 2; $n -le $want; $n++) {
        if (SlotRunning $n) { continue }
        $ps = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
        $arg = '--headless "' + $ps + '" -NoProfile -ExecutionPolicy Bypass -File "' + $Me + '" -Slot ' + $n
        try { Start-Process -FilePath "$env:SystemRoot\System32\conhost.exe" -ArgumentList $arg -WorkingDirectory $Here; Log "Started a second copy to upscale another episode at the same time (slot $n)" }
        catch { Log "Couldn't start slot ${n}: $($_.Exception.Message)" }
    }
}

# ---------- keep the PC awake while it works ----------
Add-Type -Namespace RS -Name Win -MemberDefinition @'
[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);
[DllImport("kernel32.dll")] public static extern System.IntPtr GetConsoleWindow();
[DllImport("user32.dll")] public static extern bool ShowWindow(System.IntPtr hWnd, int nCmdShow);
'@
# ES_CONTINUOUS (2147483648) + ES_SYSTEM_REQUIRED (1). Written in decimal: in Windows PowerShell 0x80000000 is a negative
# number, which doesn't fit the call and used to stop the whole script.
function Awake($on) { try { if ($on) { [void][RS.Win]::SetThreadExecutionState([uint32]2147483649) } else { [void][RS.Win]::SetThreadExecutionState([uint32]2147483648) } } catch { Log "Couldn't change the sleep setting: $($_.Exception.Message)" } }
function ShowWindow($show) { try { [void][RS.Win]::ShowWindow([RS.Win]::GetConsoleWindow(), $(if ($show) { 9 } else { 6 })) } catch {} }

# ---------- talking to Rip Station ----------
$Key = if (Test-Path $KeyFile) { (Get-Content -Raw $KeyFile).Trim() } else { '' }
function Call($path, $body) {
    $json = ($body | ConvertTo-Json -Compress -Depth 5)
    $bytes = [Text.Encoding]::UTF8.GetBytes($json)
    try {
        $r = Invoke-WebRequest -UseBasicParsing -Uri ($RS + $path) -Method Post -Body $bytes -ContentType 'application/json; charset=utf-8' `
            -Headers @{ 'X-RS-Worker' = $script:Key } -TimeoutSec 30
        return ($r.Content | ConvertFrom-Json)
    } catch [System.Net.WebException] {
        $resp = $_.Exception.Response
        if ($resp -and [int]$resp.StatusCode -eq 401) { return @{ notLetIn = $true } }
        throw
    }
}

function Pair {
    Log "Asking Rip Station to let this PC in ($PcName)"
    $r = Call '/api/upscale/hello' @{ name = $PcName }
    if ($r.ok) { return }
    $code = $r.pending
    Log "Waiting to be let in: open Rip Station, press Upscaler, then 'Let it in' (code $code)"
    $until = (Get-Date).AddMinutes(30)
    while ((Get-Date) -lt $until) {
        Start-Sleep 4
        $r = Call '/api/upscale/hello' @{ name = $PcName; code = $code }
        if ($r.token) {
            $script:Key = $r.token
            Set-Content -Encoding ASCII -Path $KeyFile -Value $r.token
            Log 'Rip Station let this PC in.'
            return
        }
        if ($r.denied) { Log "Rip Station didn't let this PC in. Trying again in 10 minutes."; Start-Sleep 600; return }
    }
}

# ---------- PC load and temperatures for the Rip Station page ----------
$NvSmi = @("$env:SystemRoot\System32\nvidia-smi.exe", 'C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe') | Where-Object { Test-Path $_ } | Select-Object -First 1
$Lhm = $null
$LhmDll = Join-Path $Here 'tools\lhm\LibreHardwareMonitorLib.dll'
if (Test-Path $LhmDll) {
    try {
        Add-Type -Path $LhmDll
        $Lhm = New-Object LibreHardwareMonitor.Hardware.Computer
        $Lhm.IsCpuEnabled = $true
        $Lhm.Open()
    } catch { $Lhm = $null; Log "CPU temperature not available: $($_.Exception.Message)" }
}
function Hw {
    $h = @{}
    try { $h.cpu = [math]::Round((Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average, 0) } catch {}
    if ($NvSmi) {
        try {
            $q = & $NvSmi "--id=$Gpu" '--query-gpu=utilization.gpu,temperature.gpu,power.draw,memory.used,memory.total' '--format=csv,noheader,nounits' 2>$null
            $p = ($q | Select-Object -First 1) -split ',\s*'
            if ($p.Count -ge 5) {
                $h.gpu = [double]$p[0]; $h.gpuTemp = [double]$p[1]; $h.vram = [double]$p[3]; $h.vramTotal = [double]$p[4]
                $w = 0.0; if ([double]::TryParse($p[2], [ref]$w)) { $h.gpuPower = $w }
            }
        } catch {}
    }
    if ($Lhm) {
        try {
            foreach ($hwItem in $Lhm.Hardware) {
                $hwItem.Update()
                $t = $hwItem.Sensors | Where-Object { $_.SensorType -eq 'Temperature' -and $_.Value } |
                    Sort-Object { if ($_.Name -match 'Tctl|Tdie|Package') { 0 } else { 1 } } | Select-Object -First 1
                if ($t) { $h.cpuTemp = [math]::Round([double]$t.Value, 0) }
            }
        } catch {}
    }
    return $h
}

# ---------- the work ----------

$Item = $null
$LastReport = [datetime]::MinValue
$Hw = @{}
function Report($pct, $step, $fps, $eta, [switch]$Force) {
    if (-not $Force -and ((Get-Date) - $script:LastReport).TotalSeconds -lt 5) { return }
    $script:LastReport = Get-Date
    $script:Hw = Hw
    if ($script:Checking) { return }                    # the TensorRT check at start-up: nothing to report
    if ($SelfTest) {
        Log ('  {0}: {1:N1}%{2}{3}  pc: {4}' -f $step, $pct, $(if ($fps) { ", $fps fps" } else { '' }), $(if ($eta -ge 0) { ", $eta s left" } else { '' }), (($script:Hw.GetEnumerator() | Sort-Object Name | ForEach-Object { "$($_.Name)=$($_.Value)" }) -join ' '))
        return
    }
    try {
        $r = Call '/api/upscale/progress' @{ id = $script:Item.id; pct = [math]::Round($pct, 1); step = $step; fps = $fps; eta = $eta; pc = $script:Hw }
        $script:NetDownSince = $null
    } catch {
        # Rip Station busy or a network hiccup: keep working and try again on the next report, for up to 3 minutes
        if (-not $script:NetDownSince) { $script:NetDownSince = Get-Date; Log "  Couldn't reach Rip Station ($($_.Exception.Message)). Carrying on." }
        if (((Get-Date) - $script:NetDownSince).TotalMinutes -gt 3) { $script:NetDownSince = $null; throw }
        return
    }
    if (-not $r.go) { throw 'STOP: Rip Station said to stop (paused or removed from the queue).' }
}

function Run-Tool($exe, [string[]]$argList, $logName, $onTick) {
    # Runs a tool hidden, its output going to a file; $onTick reads that file every few seconds to report progress.
    $out = Join-Path $script:Dir "$logName.out.txt"
    $err = Join-Path $script:Dir "$logName.err.txt"
    $quoted = $argList | ForEach-Object { if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ } }
    $p = Start-Process -FilePath $exe -ArgumentList ($quoted -join ' ') -NoNewWindow -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
    $null = $p.Handle                                   # without this, ExitCode stays empty in Windows PowerShell
    try {
        while (-not $p.HasExited) {
            Start-Sleep -Milliseconds 1500
            & $onTick $out $err
        }
        $p.WaitForExit()
    } catch {
        try { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } catch {}
        throw
    }
    if ($p.ExitCode -ne 0) {
        $tail = ((Get-Content -Tail 6 $err -ErrorAction SilentlyContinue) -join ' | ')
        throw "$logName failed (exit $($p.ExitCode)): $tail"
    }
}

function TailText($file) { try { $fs = [IO.File]::Open($file, 'Open', 'Read', 'ReadWrite'); try { $n = [Math]::Min($fs.Length, 8192); [void]$fs.Seek(-$n, 'End'); $b = New-Object byte[] $n; [void]$fs.Read($b, 0, $n); return [Text.Encoding]::UTF8.GetString($b) } finally { $fs.Close() } } catch { return '' } }

function Rate($s) {
    # '30000/1001' -> 29.97
    if ("$s" -match '^(\d+)/(\d+)$' -and [int]$Matches[2] -gt 0) { return [int]$Matches[1] / [double][int]$Matches[2] }
    return 0.0
}

function Probe($file) {
    $j = & $Ffprobe -v error -show_streams -show_format -of json $file | Out-String | ConvertFrom-Json
    return $j
}

function Copy-WithProgress($src, $dst, $step, $from, $span) {
    $in = [IO.File]::OpenRead($src); $outS = [IO.File]::Create($dst)
    try {
        $buf = New-Object byte[] (8MB); $total = $in.Length; $done = 0; $t0 = Get-Date
        while (($n = $in.Read($buf, 0, $buf.Length)) -gt 0) {
            $outS.Write($buf, 0, $n); $done += $n
            $el = ((Get-Date) - $t0).TotalSeconds; $rate = if ($el -gt 0) { $done / $el } else { 0 }
            $eta = if ($rate -gt 0) { [int](($total - $done) / $rate) } else { -1 }
            Report ($from + $span * $done / [Math]::Max(1, $total)) $step 0 $eta
        }
    } finally { $in.Close(); $outS.Close() }
}

# ---------- TensorRT: the same Real-ESRGAN model, compiled for this graphics card ----------
function Ensure-Python {
    # VapourSynth needs Python next to it. The embeddable Python (about 11 MB) is downloaded once from python.org.
    if (Test-Path (Join-Path $VsDir 'python.exe')) { return }
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}
    $zip = Join-Path $VsDir 'python-embed.zip'
    $got = $null
    foreach ($minor in 14, 13) {
        for ($p = 12; $p -ge 0 -and -not $got; $p--) {
            $u = "https://www.python.org/ftp/python/3.$minor.$p/python-3.$minor.$p-embed-amd64.zip"
            try { $oldPP = $ProgressPreference; $ProgressPreference = 'SilentlyContinue'; Invoke-WebRequest -UseBasicParsing -Uri $u -OutFile $zip -TimeoutSec 120; $got = "3.$minor.$p" }
            catch { Remove-Item -Force -ErrorAction SilentlyContinue $zip } finally { $ProgressPreference = $oldPP }
        }
        if ($got) { break }
    }
    if (-not $got) { throw "couldn't download Python from python.org" }
    Expand-Archive -LiteralPath $zip -DestinationPath $VsDir -Force
    Remove-Item -Force $zip
    $pth = Get-ChildItem -Path $VsDir -Filter 'python3*._pth' | Select-Object -First 1
    if (-not $pth) { throw 'the Python download has no ._pth file' }
    Add-Content -Encoding ASCII -Path $pth.FullName -Value 'Lib\site-packages'
    Log "Installed Python $got for VapourSynth in $VsDir"
}

function Use-Trt {
    if ($script:TrtOff -or $Engine -ne 'tensorrt' -or $Model -ne 'realesr-animevideov3') { return $false }
    if (-not (Test-Path $VsPipe)) { return $false }
    try { Ensure-Python } catch { Log "TensorRT can't be used: $($_.Exception.Message). Using Video2X."; $script:TrtOff = $true; return $false }
    return $true
}

function Upscale-Trt($pre, $up, $outW, $outH, $frames, $rate) {
    # vspipe (VapourSynth) reads the prepared video, runs Real-ESRGAN 4x with TensorRT in half precision, shrinks it to
    # 1440x1080 (BT.709) and pipes it to ffmpeg's NVENC encoder. The first run builds the TensorRT engine for this card
    # (a few minutes); only one copy builds at a time, the other waits.
    $vpy = Join-Path $script:Dir 'upscale.vpy'
    $vsErr = Join-Path $script:Dir 'vspipe.err.txt'
    $py = @"
import vapoursynth as vs
import vsmlrt
core = vs.core
clip = core.ffms2.Source(source=r'$pre', cache=False, fpsnum=$($rate[0]), fpsden=$($rate[1]))
clip = core.resize.Bicubic(clip, format=vs.RGBH, matrix_in_s='170m')
clip = vsmlrt.RealESRGAN(clip, model=vsmlrt.RealESRGANModel.animevideov3,
    backend=vsmlrt.Backend.TRT(fp16=True, num_streams=2, output_format=1, device_id=$Gpu))
clip = core.resize.Spline36(clip, width=$outW, height=$outH, format=vs.YUV420P10, matrix_s='709')
clip.set_output()
"@
    [IO.File]::WriteAllText($vpy, $py, (New-Object Text.UTF8Encoding $false))
    $enc = "-c:v $Encoder -crf $Quality -preset medium -pix_fmt yuv420p10le"
    if ($Encoder -like '*nvenc*') { $enc = "-c:v $Encoder -preset p6 -tune hq -rc vbr -cq $Quality -b:v 0 -pix_fmt p010le -profile:v main10" }
    $line = '/s /c ""' + $VsPipe + '" -c y4m -p "' + $vpy + '" - 2>"' + $vsErr + '" | "' + $Ffmpeg + '" -hide_banner -y -f yuv4mpegpipe -i - ' + $enc +
            ' -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv "' + $up + '""'
    $out = Join-Path $script:Dir 'trt.out.txt'; $err = Join-Path $script:Dir 'trt.err.txt'

    $build = New-Object System.Threading.Mutex($false, 'Global\PokemonUpscalerTrtBuild')
    $script:TrtHeld = $false
    $t0 = Get-Date
    while (-not $script:TrtHeld) {
        try { $script:TrtHeld = $build.WaitOne(3000) } catch [System.Threading.AbandonedMutexException] { $script:TrtHeld = $true }
        if (-not $script:TrtHeld) { Report 10 'Waiting while the other copy prepares the graphics card' 0 -1 }
    }
    $tStart = Get-Date; $script:TrtFirst = $null; $script:UpFps = 0
    try {
        $p = Start-Process -FilePath "$env:SystemRoot\System32\cmd.exe" -ArgumentList $line -NoNewWindow -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
        $null = $p.Handle
        try {
            while (-not $p.HasExited) {
                Start-Sleep -Milliseconds 1500
                $t = TailText $vsErr
                $m = [regex]::Matches($t, 'Frame:\s*(\d+)/(\d+)')
                $done = 0; $tot = $frames
                if ($m.Count) { $last = $m[$m.Count - 1]; $done = [int]$last.Groups[1].Value; if ([int]$last.Groups[2].Value -gt 0) { $tot = [int]$last.Groups[2].Value } }
                if ($done -gt 0 -and -not $script:TrtFirst) {
                    $script:TrtFirst = Get-Date
                    if ($script:TrtHeld) { $build.ReleaseMutex(); $script:TrtHeld = $false }
                    Log ('  TensorRT ready after {0:N0} s' -f ((Get-Date) - $tStart).TotalSeconds)
                }
                if (-not $script:TrtFirst) {
                    $step = if (((Get-Date) - $tStart).TotalSeconds -gt 25) { 'Preparing the graphics card (first time only, a few minutes)' } else { 'Starting TensorRT' }
                    Report 10 $step 0 -1
                    continue
                }
                $el = ((Get-Date) - $script:TrtFirst).TotalSeconds
                $fps = if ($el -gt 0) { [math]::Round($done / $el, 1) } else { 0 }
                $script:UpFps = $fps
                $frac = if ($tot -gt 0) { [Math]::Min(1, $done / $tot) } else { 0 }
                $eta = if ($fps -gt 0 -and $tot -gt 0) { [int](($tot - $done) / $fps) } else { -1 }
                Report (10 + 85 * $frac) 'Upscaling on the graphics card (TensorRT)' $fps $eta
            }
            $p.WaitForExit()
        } catch {
            try { Get-CimInstance Win32_Process -Filter "ParentProcessId=$($p.Id)" | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } } catch {}
            try { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } catch {}
            throw
        }
        if ($p.ExitCode -ne 0 -or -not (Test-Path $up)) {
            $why = ((TailText $vsErr) -replace 'Frame:\s*\d+/\d+(\s*\([\d.]+ fps\))?', '' -replace '[\r\n]+', ' | ').Trim(' |')
            if (-not $why) { $why = ((TailText $err) -replace '[\r\n]+', ' | ').Trim(' |') }
            if ($why.Length -gt 600) { $why = '...' + $why.Substring($why.Length - 600) }
            throw "TensorRT upscale failed (exit $($p.ExitCode)): $why"
        }
    } finally {
        if ($script:TrtHeld) { try { $build.ReleaseMutex() } catch {}; $script:TrtHeld = $false }
        $build.Dispose()
    }
    return $(if ($script:TrtFirst) { $true } else { $false })
}

function Upscale-V2x($pre, $up, $frames) {
    $enc = @('-c', $Encoder)
    if ($Encoder -like '*nvenc*') { $enc += @('-e', 'preset=p6', '-e', 'tune=hq', '-e', 'rc=vbr', '-e', "cq=$Quality") }
    elseif ($Encoder -eq 'libx265') { $enc += @('-e', "crf=$Quality", '-e', 'preset=medium') }
    $tUp = Get-Date
    $script:UpFps = 0
    Run-Tool $V2x (@('-i', $pre, '-o', $up, '-p', 'realesrgan', '-s', '2', '--realesrgan-model', $Model, '--pix-fmt', 'p010le') + $enc) 'upscale' {
        param($o, $e)
        $t = TailText $o                                   # Video2X writes 'frame=123/39600 (0.31%); fps=40.1; ...'
        $m = [regex]::Matches($t, 'frame=(\d+)/(\d+)')
        $done = 0; $tot = $frames
        if ($m.Count) { $last = $m[$m.Count - 1]; $done = [int]$last.Groups[1].Value; if ([int]$last.Groups[2].Value -gt 0) { $tot = [int]$last.Groups[2].Value } }
        $el = ((Get-Date) - $tUp).TotalSeconds
        $fps = if ($el -gt 0 -and $done -gt 0) { [math]::Round($done / $el, 1) } else { 0 }
        $script:UpFps = $fps
        $frac = if ($tot -gt 0) { [Math]::Min(1, $done / $tot) } else { 0 }
        $eta = if ($fps -gt 0 -and $tot -gt 0) { [int](($tot - $done) / $fps) } else { -1 }
        Report (10 + 85 * $frac) 'Upscaling on the graphics card' $fps $eta
    }
}

function Do-Item($it) {
    $script:Item = $it
    $script:Dir = Join-Path $Work $it.id
    if (Test-Path $script:Dir) { Remove-Item -Recurse -Force $script:Dir }
    New-Item -ItemType Directory -Force -Path $script:Dir | Out-Null
    $src = Join-Path $TvRoot ($it.rel -replace '/', '\')
    $dvd = Join-Path $script:Dir 'dvd.mkv'
    $pre = Join-Path $script:Dir 'prepared.mkv'
    $up  = Join-Path $script:Dir 'upscaled.mkv'
    $fin = Join-Path $script:Dir 'final.mkv'
    Log "Starting $($it.label): $src"
    $t0 = Get-Date

    # 1. copy the DVD episode from the NAS (0-3%)
    if (-not (Test-Path -LiteralPath $src)) { throw "Can't find $src on the NAS" }
    Copy-WithProgress $src $dvd 'Copying the DVD episode from the NAS' 0 3
    Process-Episode $dvd $pre $up $fin

    # 6. send it to the NAS (96-100%)
    $dropDir = Join-Path $TvRoot '.upscale'
    New-Item -ItemType Directory -Force -Path $dropDir | Out-Null
    $part = Join-Path $dropDir ($it.id + '.part')
    $final = Join-Path $dropDir ($it.id + '.mkv')
    Remove-Item -Force -ErrorAction SilentlyContinue $part, $final
    Copy-WithProgress $fin $part 'Sending the upscaled episode to the NAS' 96 4
    if ((Get-Item $part).Length -ne (Get-Item $fin).Length) { throw 'The copy on the NAS is the wrong size' }
    Rename-Item -LiteralPath $part -NewName ($it.id + '.mkv')
    $r = Call '/api/upscale/done' @{ id = $it.id }
    if (-not $r.ok) { Remove-Item -Force -ErrorAction SilentlyContinue $final; throw 'STOP: Rip Station no longer wanted this episode.' }
    Log ("Finished {0} in {1:hh\:mm\:ss} ({2:N1} GB)" -f $it.label, ((Get-Date) - $t0), ((Get-Item $fin).Length / 1GB))
}

function Process-Episode($dvd, $pre, $up, $fin) {
    # 2. what is it: size, shape, frame rate, interlacing
    $info = Probe $dvd
    $v = $info.streams | Where-Object { $_.codec_type -eq 'video' } | Select-Object -First 1
    $dur = [double]$info.format.duration
    $w = [int]$v.width; $h = [int]$v.height
    $dar = 4.0 / 3.0
    if ($v.display_aspect_ratio -match '^(\d+):(\d+)$' -and [int]$Matches[2] -gt 0) { $dar = [int]$Matches[1] / [double][int]$Matches[2] }
    elseif ($h -gt 0) { $dar = $w / [double]$h }
    $outH = 1080
    $outW = [int]([math]::Round($outH * $dar / 4) * 4)          # 1440 for 4:3, 1920 for 16:9
    $preW = [int]($outW / 2); $preH = [int]($outH / 2)        # Real-ESRGAN doubles it
    Log ("  {0}x{1}, {2}, field order {3}, {4} -> {5}x{6}" -f $w, $h, $v.display_aspect_ratio, $v.field_order, (New-TimeSpan -Seconds $dur).ToString('hh\:mm\:ss'), $outW, $outH)

    # 3. deinterlace and square the pixels (3-10%), lossless in between. Pokémon DVDs are 24 fps animation stored as
    # 30 fps TV video (3:2 pulldown): matching the fields back together and dropping the 1-in-5 repeated frame gives the
    # original 23.976 fps. Pans play smoothly and there are 20% fewer frames to upscale.
    $prog = Join-Path $script:Dir 'prepare.progress.txt'
    $fr = Rate $v.avg_frame_rate; if ($fr -le 0) { $fr = Rate $v.r_frame_rate }
    $film = $Ivtc -and $Deint -and $v.field_order -and $v.field_order -ne 'progressive' -and $fr -gt 29.9 -and $fr -lt 30.0
    $first = if ($film) { "fieldmatch=order=auto:combmatch=full,$Deint,decimate" } else { $Deint }
    Log ('  frame rate: {0}' -f $(if ($film) { '23.976 fps (3:2 pulldown removed)' } else { 'kept as it is ({0:N3} fps)' -f $fr }))
    $vf = (@($first, "scale=${preW}:${preH}:flags=lanczos", 'setsar=1') | Where-Object { $_ }) -join ','
    Run-Tool $Ffmpeg @('-hide_banner', '-y', '-i', $dvd, '-map', '0:v:0', '-vf', $vf, '-c:v', 'ffv1', '-level', '3', '-pix_fmt', 'yuv420p', '-an', '-sn', '-dn',
        '-progress', $prog, '-nostats', $pre) 'prepare' {
        param($o, $e)
        $t = TailText $prog
        $m = [regex]::Matches($t, 'out_time_us=(\d+)')
        if ($m.Count -and $dur -gt 0) { $s = [double]$m[$m.Count - 1].Groups[1].Value / 1e6; Report (3 + 7 * [Math]::Min(1, $s / $dur)) 'Deinterlacing' 0 -1 }
    }

    # 4. upscale on the graphics card (10-95%)
    $frames = 0
    try { $pi = & $Ffprobe -v error -count_packets -select_streams v:0 -show_entries stream=nb_read_packets -of csv=p=0 $pre; $frames = [int]($pi | Select-Object -First 1) } catch {}
    $script:UsedEngine = 'Video2X'
    if (Use-Trt) {
        try {
            # (not "$rs": PowerShell names ignore case, and $RS is Rip Station's address)
            $preRate = (& $Ffprobe -v error -select_streams v:0 -show_entries stream=r_frame_rate -of csv=p=0 $pre | Select-Object -First 1)
            $rate = if ("$preRate" -match '^(\d+)/(\d+)') { @([int]$Matches[1], [int]$Matches[2]) } else { @(24000, 1001) }
            [void](Upscale-Trt $pre $up $outW $outH $frames $rate)
            $script:UsedEngine = 'TensorRT'
        } catch {
            if ($_.Exception.Message -like 'STOP:*') { throw }
            $script:TrtFails = 1 + [int]$script:TrtFails
            Log "  $($_.Exception.Message)"
            if ($script:TrtFails -ge 2) { $script:TrtOff = $true; Log '  TensorRT failed twice: this copy uses Video2X from now on (restart the upscaler to try again).' }
            Log '  Upscaling this episode with Video2X instead.'
            Remove-Item -Force -ErrorAction SilentlyContinue $up
        }
    }
    if ($script:UsedEngine -ne 'TensorRT') { Upscale-V2x $pre $up $frames }

    # 5. put the sound, subtitles and chapters back (95-96%)
    Report 95 'Adding the sound and subtitles' 0 -1 -Force
    Run-Tool $Ffmpeg @('-hide_banner', '-y', '-i', $up, '-i', $dvd, '-map', '0:v:0', '-map', '1:a?', '-map', '1:s?', '-map_chapters', '1', '-map_metadata', '1',
        '-c', 'copy', '-metadata:s:v:0', "title=1080p Upscale ($Model, $($script:UsedEngine))", '-metadata:s:v:0', 'language=eng', $fin) 'mux' { param($o, $e) Report 95.5 'Adding the sound and subtitles' 0 -1 }
    $chk = Probe $fin
    $fv = $chk.streams | Where-Object { $_.codec_type -eq 'video' } | Select-Object -First 1
    $fd = [double]$chk.format.duration
    if ([int]$fv.height -lt 1000) { throw "The upscaled episode is only $($fv.width)x$($fv.height)" }
    if ([Math]::Abs($fd - $dur) -gt 2) { throw ("The upscaled episode is {0:N0} s long but the DVD episode is {1:N0} s" -f $fd, $dur) }
    $na = @($info.streams | Where-Object { $_.codec_type -eq 'audio' }).Count
    $nf = @($chk.streams | Where-Object { $_.codec_type -eq 'audio' }).Count
    if ($na -ne $nf) { throw "Sound tracks went missing ($nf of $na)" }
    Log ("  upscaled: {0}x{1}, {2:N0} s, {3:N2} GB, {4:N1} fps on the graphics card with {5}" -f $fv.width, $fv.height, $fd, ((Get-Item $fin).Length / 1GB), $script:UpFps, $script:UsedEngine)
}

# ---------- self test: a made-up DVD clip through the same steps ----------
function New-TestClip($dvd) {
    $err = $dvd + '.err.txt'
    $a = '-hide_banner -loglevel error -y -f lavfi -i testsrc2=size=720x480:rate=60000/1001,format=yuv420p -f lavfi -i sine=frequency=440:sample_rate=48000 ' +
         '-t 30 -vf interlace=scan=tff,setdar=4/3 -c:v mpeg2video -flags +ildct+ilme -b:v 6M -c:a ac3 -ac 2 -b:a 192k "' + $dvd + '"'
    for ($i = 1; $i -le 2 -and -not (Test-Path $dvd); $i++) {
        $p = Start-Process -FilePath $Ffmpeg -ArgumentList $a -NoNewWindow -PassThru -Wait -RedirectStandardError $err -RedirectStandardOutput ($dvd + '.out.txt')
        if (-not (Test-Path $dvd)) { Log ("  test clip try {0} failed (exit {1}): {2}" -f $i, $p.ExitCode, ((Get-Content $err -ErrorAction SilentlyContinue) -join ' | ')); Start-Sleep 3 }
    }
}

function Diag-Trt {
    # What's wrong with TensorRT: the graphics driver, and whether VapourSynth can load the TensorRT plugin
    if ($NvSmi) { try { $d = & $NvSmi --query-gpu=name,driver_version --format=csv,noheader 2>$null; Log "  diagnosis: graphics card and driver: $d" } catch {} }
    $diag = Join-Path $script:Dir 'diag.vpy'
    $py = @'
import os, sys
import vapoursynth as vs
core = vs.core
p = os.path.join(os.path.dirname(vs.__file__), 'plugins')
print('vapoursynth', vs.__version__, 'python', sys.version.split()[0], file=sys.stderr)
for dll in ('vstrt.dll', 'ffms2.dll'):
    try:
        core.std.LoadPlugin(os.path.join(p, dll)); print('loaded', dll, file=sys.stderr)
    except Exception as e:
        print('LoadPlugin', dll, '-', e, file=sys.stderr)
print('plugins:', ' '.join(sorted(x.namespace for x in core.plugins())), file=sys.stderr)
try:
    print('trt version:', core.trt.Version(), file=sys.stderr)
    print('trt device:', core.trt.DeviceProperties(0), file=sys.stderr)
except Exception as e:
    print('trt not usable -', e, file=sys.stderr)
core.std.BlankClip(length=1).set_output()
'@
    [IO.File]::WriteAllText($diag, $py, (New-Object Text.UTF8Encoding $false))
    $o = Join-Path $script:Dir 'diag.out.txt'; $e = Join-Path $script:Dir 'diag.err.txt'
    try {
        $p = Start-Process -FilePath $VsPipe -ArgumentList ('--info "' + $diag + '" -') -NoNewWindow -PassThru -Wait -RedirectStandardOutput $o -RedirectStandardError $e
        foreach ($l in @(Get-Content $e -ErrorAction SilentlyContinue) + @(Get-Content $o -ErrorAction SilentlyContinue) | Where-Object { $_ } | Select-Object -First 40) { Log "  diagnosis: $l" }
    } catch { Log "  diagnosis: vspipe didn't run: $($_.Exception.Message)" }
}

function Check-Trt {
    # Once, at start-up: build the TensorRT engine and time it on a made-up clip, so the first real episode doesn't wait
    Log 'Checking TensorRT on a made-up 30-second clip (the first time it prepares the graphics card, a few minutes)'
    $script:Checking = $true
    $script:Item = @{ id = 'trt-check' }
    $script:Dir = Join-Path $Work 'trt-check'
    try {
        if (Test-Path $script:Dir) { Remove-Item -Recurse -Force $script:Dir }
        New-Item -ItemType Directory -Force -Path $script:Dir | Out-Null
        $dvd = Join-Path $script:Dir 'dvd.mkv'
        New-TestClip $dvd
        if (-not (Test-Path $dvd)) { throw 'could not make the test clip' }
        $t0 = Get-Date
        Process-Episode $dvd (Join-Path $script:Dir 'prepared.mkv') (Join-Path $script:Dir 'upscaled.mkv') (Join-Path $script:Dir 'final.mkv')
        if ($script:UsedEngine -eq 'TensorRT') {
            Set-Content -Encoding ASCII -Path (Join-Path $VsDir 'trt-ok.txt') -Value ('{0}  {1:N1} fps' -f (Get-Date -Format s), $script:UpFps)
            Log ('TensorRT works: {0:N1} fps on the graphics card (check took {1:N0} s)' -f $script:UpFps, ((Get-Date) - $t0).TotalSeconds)
        } else { Log 'TensorRT check: it used Video2X instead (see the lines above).'; Diag-Trt }
    } catch {
        Log "TensorRT check failed: $($_.Exception.Message)"
        Diag-Trt
        # Is Video2X itself fine? Try it on the same clip at 24 fps and at 30 fps
        foreach ($try24 in $true, $false) {
            $keepTrt = $script:TrtOff; $keepIvtc = $Ivtc
            $script:TrtOff = $true; $script:Ivtc = $try24
            try {
                Process-Episode $dvd (Join-Path $script:Dir ('v2x-pre-' + $try24 + '.mkv')) (Join-Path $script:Dir ('v2x-up-' + $try24 + '.mkv')) (Join-Path $script:Dir ('v2x-fin-' + $try24 + '.mkv'))
                Log ("  diagnosis: Video2X works at {0} ({1:N1} fps)" -f $(if ($try24) { '24 fps' } else { '30 fps' }), $script:UpFps)
            } catch { Log ("  diagnosis: Video2X fails at {0}: {1}" -f $(if ($try24) { '24 fps' } else { '30 fps' }), $_.Exception.Message) }
            finally { $script:TrtOff = $keepTrt; $script:Ivtc = $keepIvtc }
        }
    }
    finally {
        $script:Checking = $false; $script:Item = $null
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $script:Dir
    }
}

if ($SelfTest) {
    ShowWindow $true
    $out = Join-Path $LogDir 'self-test-tools.txt'
    & $V2x --help *> $out
    '----- video2x --list-devices' | Add-Content $out; & $V2x --list-devices *>> $out
    '----- video2x --version' | Add-Content $out; & $V2x --version *>> $out
    '----- ffmpeg nvenc encoders' | Add-Content $out; & $Ffmpeg -hide_banner -encoders 2>$null | Select-String 'nvenc' | Add-Content $out
    Log "Self test: tool details saved to $out"
    Log "Self test: engine setting '$Engine', TensorRT available: $(Use-Trt)"
    Awake $true; Awake $false
    Log 'Self test: keep-awake works'
    $script:Item = @{ id = 'selftest' }
    $script:Dir = Join-Path $Work 'selftest'
    if (Test-Path $script:Dir) { Remove-Item -Recurse -Force $script:Dir }
    New-Item -ItemType Directory -Force -Path $script:Dir | Out-Null
    $dvd = Join-Path $script:Dir 'dvd.mkv'
    Log 'Self test: making a 30-second interlaced DVD-size clip with sound'
    New-TestClip $dvd
    if (-not (Test-Path $dvd)) { Log 'SELF TEST FAILED: could not make the test clip (see the red lines above)'; Read-Host | Out-Null; exit }
    $t0 = Get-Date
    try {
        Process-Episode $dvd (Join-Path $script:Dir 'prepared.mkv') (Join-Path $script:Dir 'upscaled.mkv') (Join-Path $script:Dir 'final.mkv')
        Log ('SELF TEST PASSED in {0:N0} s. The upscaled clip is {1}' -f ((Get-Date) - $t0).TotalSeconds, (Join-Path $script:Dir 'final.mkv'))
    } catch {
        Log "SELF TEST FAILED: $($_.Exception.Message)"
    }
    Write-Host ''; Write-Host 'You can close this window.'
    Read-Host | Out-Null
    exit
}

# ---------- main loop ----------
Log "Pokémon Upscaler $Version started. Rip Station: $RS, TV Shows: $TvRoot, model: $Model, engine: $Engine, encoder: $Encoder, episodes at once: $AtOnce, 24 fps: $Ivtc"
foreach ($t in @($Ffmpeg, $Ffprobe, $V2x)) { if (-not (Test-Path $t)) { Log "Missing $t - the tools aren't installed."; Start-Sleep 30; exit 1 } }
if (-not (Test-Path $TvRoot)) {
    # the mapped drive may not be connected yet at sign-in: use its network path instead
    $letter = $TvRoot.Substring(0, 1)
    $unc = (Get-ItemProperty -Path "HKCU:\Network\$letter" -ErrorAction SilentlyContinue).RemotePath
    if ($unc) { $TvRoot = $unc.TrimEnd('\') + '\'; Log "Using $TvRoot for TV Shows" }
}
if ($Slot -eq 1 -and (Use-Trt) -and -not (Test-Path (Join-Path $VsDir 'trt-ok.txt'))) { Check-Trt }
$idleNote = ''
trap { Log "The upscaler stopped because of an error: $($_.Exception.Message) (line $($_.InvocationInfo.ScriptLineNumber))"; break }
if ($Slot -gt 1) { Start-Sleep 20 }                       # let slot 1 take the first episode
while ($true) {
    try {
        Restart-IfUpdated                                   # between episodes: pick up a newly installed version
        if ($Slot -gt 1) {
            # the extra copies stop when slot 1 is gone (Uninstall) or "atOnce" was lowered
            if (-not (SlotRunning 1)) { Log 'Slot 1 is not running. This copy stops.'; exit }
            if (-not $Key) { $Key = if (Test-Path $KeyFile) { (Get-Content -Raw $KeyFile).Trim() } else { '' } }
            if (-not $Key) { Start-Sleep 30; continue }  # slot 1 does the asking to be let in
        }
        if (-not $Key) { Pair; continue }
        Start-OtherSlots
        $r = Call '/api/upscale/next' @{ name = $PcName; slot = $Slot }
        if ($r.notLetIn) {
            $Key = ''
            if ($Slot -eq 1) { Remove-Item -Force -ErrorAction SilentlyContinue $KeyFile } else { Start-Sleep 30 }   # only slot 1 asks again
            continue
        }
        if ($r.atOnce) { $script:ServerAtOnce = [Math]::Max(1, [Math]::Min(4, [int]$r.atOnce)) }
        if (-not $r.item) {
            Awake $false
            $note = if ($r.paused) { 'Paused in Rip Station.' } elseif ($r.slotOff) { "Rip Station is set to $($r.atOnce) episode(s) at once, so this copy waits." } else { 'Nothing to upscale. Checking again every minute.' }
            if ($note -ne $idleNote) { Log $note; $idleNote = $note }
            # keep telling Rip Station this PC is here
            Start-Sleep 60
            [void](Call '/api/upscale/hello' @{ name = $PcName })
            continue
        }
        $idleNote = ''
        Awake $true
        try {
            Do-Item $r.item
        } catch {
            $why = $_.Exception.Message
            if ($why -like 'STOP:*') { Log "Stopped $($r.item.label): $($why.Substring(6))"; continue }
            Log "FAILED $($r.item.label): $why"
            try { [void](Call '/api/upscale/fail' @{ id = $r.item.id; error = $why }) } catch {}
        } finally {
            $script:Item = $null
            if ($script:Dir -and (Test-Path $script:Dir)) { Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $script:Dir }
        }
    } catch {
        Awake $false
        $msg = "Can't reach Rip Station ($($_.Exception.Message)). Trying again in a minute."
        if ($msg -ne $idleNote) { Log $msg; $idleNote = $msg }
        Start-Sleep 60
    }
}

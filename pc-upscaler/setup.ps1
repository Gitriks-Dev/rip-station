# Installs or removes the Pokémon Upscaler's sign-in shortcut. Run through Install.cmd / Uninstall.cmd.
param([string]$Action = 'install')
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Script = Join-Path $Here 'Pokemon Upscaler.ps1'
$Link = Join-Path ([Environment]::GetFolderPath('Startup')) 'Pokemon Upscaler.lnk'
$PowerShell = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$Conhost = "$env:SystemRoot\System32\conhost.exe"
function Stop-Upscaler {
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -like '*Pokemon Upscaler.ps1*' -and $_.CommandLine -notlike '*-SelfTest*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; Write-Host "Stopped the running upscaler ($($_.ProcessId))." }
}
if ($Action -eq 'install') {
    $sh = (New-Object -ComObject WScript.Shell).CreateShortcut($Link)
    # conhost --headless runs PowerShell with no window at all (Windows 11 would otherwise open a Terminal window)
    $sh.TargetPath = $Conhost
    $sh.Arguments = '--headless "' + $PowerShell + '" -NoProfile -ExecutionPolicy Bypass -File "' + $Script + '"'
    $sh.WorkingDirectory = $Here
    $sh.WindowStyle = 7
    $sh.Description = 'Pokémon Upscaler for Rip Station'
    $sh.Save()
    Write-Host "The Pokémon Upscaler now starts when you sign in ($Link)."
    Stop-Upscaler
    Start-Process -FilePath $sh.TargetPath -ArgumentList $sh.Arguments -WorkingDirectory $Here
    Start-Sleep 5
    $running = Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -like '*Pokemon Upscaler.ps1*' }
    if ($running) {
        Write-Host 'It is running in the background now, with no window. You can close this window.'
        Write-Host 'Check on it in Rip Station: press Upscaler. To stop it for good, run Uninstall.cmd.'
    } else {
        Write-Host "It didn't start. See the newest file in $Here\logs, or send this to Claude."
    }
} else {
    Remove-Item -Force -ErrorAction SilentlyContinue $Link
    Stop-Upscaler
    Write-Host 'The Pokémon Upscaler no longer starts when you sign in.'
}

# Records the screen and microphone to an MP4. Stop with q (or Ctrl+C) in this window.
#   .\scripts\record_demo.ps1                    # lists microphones, then uses the first one
#   .\scripts\record_demo.ps1 -Mic "Microphone (Realtek(R) Audio)"
param([string]$Mic = "", [string]$Out = "")
if (-not $Out) { $Out = Join-Path $PSScriptRoot ("..\demo_" + (Get-Date -Format "yyyyMMdd_HHmmss") + ".mp4") }
if (-not $Mic) {
    $list = ffmpeg -hide_banner -list_devices true -f dshow -i dummy 2>&1 | Out-String
    $mics = [regex]::Matches($list, '"([^"]+)" \(audio\)') | ForEach-Object { $_.Groups[1].Value }
    if (-not $mics) { Write-Error "No microphone found."; exit 1 }
    Write-Host "Microphones:"; $mics | ForEach-Object { Write-Host "  $_" }
    $Mic = $mics[0]
}
Write-Host "Recording with '$Mic' to $Out . Press q to stop."
ffmpeg -hide_banner -loglevel warning -f gdigrab -framerate 30 -draw_mouse 1 -i desktop `
       -f dshow -i "audio=$Mic" `
       -c:v libx264 -preset veryfast -crf 23 -pix_fmt yuv420p -c:a aac -b:a 128k $Out
Write-Host "Saved $Out"

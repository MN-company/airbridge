# AirBridge: scarica l'ultima versione, la installa come app e la apre.
# Lo stesso comando serve anche per aggiornare.
#   irm https://mn-company.github.io/bluetooth-gemini-chat/install.ps1 | iex
# Per provarlo con un pacchetto gia' scaricato: $env:AIRBRIDGE_PACKAGE. Senza aprire: $env:AIRBRIDGE_NO_OPEN.
& {
  $ErrorActionPreference = 'Stop'
  $ProgressPreference = 'SilentlyContinue'  # la barra di Windows PowerShell rallenta molto i download
  $repo = 'MN-company/bluetooth-gemini-chat'
  $target = Join-Path $env:LOCALAPPDATA 'Programs\AirBridge'
  $work = Join-Path ([IO.Path]::GetTempPath()) ('airbridge-' + [guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory $work | Out-Null
  try {
    $zip = Join-Path $work 'AirBridge.zip'
    if ($env:AIRBRIDGE_PACKAGE) {
      Copy-Item $env:AIRBRIDGE_PACKAGE $zip
    } else {
      Write-Host 'Scarico AirBridge...'
      [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
      Invoke-WebRequest -UseBasicParsing "https://github.com/$repo/releases/latest/download/AirBridge-windows.zip" -OutFile $zip
    }
    $new = Join-Path $work 'new'
    Expand-Archive $zip $new
    if (-not (Test-Path (Join-Path $new 'AirBridge.exe'))) { throw 'il file scaricato non e'' completo.' }

    $exe = Join-Path $target 'AirBridge.exe'
    Get-Process AirBridge -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe } | Stop-Process -Force
    Start-Sleep 1
    New-Item -ItemType Directory (Split-Path $target) -Force | Out-Null
    # Prima si mette da parte la versione di prima: se qualcosa va storto torna al suo posto.
    $old = "$target.old"
    if (Test-Path $old) { Remove-Item $old -Recurse -Force }
    if (Test-Path $target) { Move-Item $target $old }
    try {
      Copy-Item $new $target -Recurse
    } catch {
      if (Test-Path $target) { Remove-Item $target -Recurse -Force }
      if (Test-Path $old) { Move-Item $old $target }
      throw
    }
    if (Test-Path $old) { Remove-Item $old -Recurse -Force }

    $shell = New-Object -ComObject WScript.Shell
    foreach ($place in 'Programs', 'Desktop') {
      $link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath($place)) 'AirBridge.lnk'))
      $link.TargetPath = $exe
      $link.WorkingDirectory = $target
      $link.Save()
    }
    Write-Host 'Installato. Trovi AirBridge nel menu Start e sul desktop.'
    if (-not $env:AIRBRIDGE_NO_OPEN) { Start-Process $exe }
  } catch {
    Write-Host "Installazione non riuscita: $($_.Exception.Message)" -ForegroundColor Red
    if ($env:CI) { throw }
  } finally {
    Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
  }
}

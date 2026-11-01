# Starts the API (auto-reload) and the Vite dev server. Open http://localhost:5173
# Run from anywhere: powershell -File scripts\dev.ps1
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path (Join-Path $root "web\node_modules"))) {
  Write-Host "Installing web dependencies..."
  Push-Location (Join-Path $root "web"); npm install; Pop-Location
}
$api = Start-Process -FilePath $py -ArgumentList "-m","api","--port","8000","--reload" -WorkingDirectory $root -PassThru -NoNewWindow
try {
  Push-Location (Join-Path $root "web")
  npm run dev          # blocks until Ctrl+C
} finally {
  Pop-Location
  if ($api -and -not $api.HasExited) { Stop-Process -Id $api.Id -Force }
}

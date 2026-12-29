param(
    [ValidateSet("iniciar", "detener", "reiniciar", "estado")]
    [string]$Accion = "estado"
)

# Control del servicio de Apolo en Windows (sin ventana de terminal visible).
# Uso:
#   .\scripts\apolo.bat iniciar | detener | reiniciar | estado

$Proyecto = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Datos = Join-Path $env:LOCALAPPDATA "apolo"
$ArchivoPid = Join-Path $Datos "pid"
$ArchivoPuerto = Join-Path $Datos "puerto"
$Log = Join-Path $Datos "servicio.log"
$Python = Join-Path $Proyecto ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { $Python = "python" }

function En-Marcha {
    if (-not (Test-Path $ArchivoPid)) { return $false }
    $p = (Get-Content $ArchivoPid -ErrorAction SilentlyContinue | Select-Object -First 1)
    if (-not $p) { return $false }
    return $null -ne (Get-Process -Id ([int]$p) -ErrorAction SilentlyContinue)
}

function Enviar-Orden([string]$Orden) {
    if (-not (Test-Path $ArchivoPuerto)) { return $false }
    $puerto = [int](Get-Content $ArchivoPuerto -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($puerto -le 0) { return $false }
    try {
        $cli = New-Object System.Net.Sockets.TcpClient("127.0.0.1", $puerto)
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($Orden)
        $cli.GetStream().Write($bytes, 0, $bytes.Length)
        $cli.Close()
        return $true
    } catch {
        return $false
    }
}

function Detener-Servicio {
    if (-not (En-Marcha)) { return }
    $null = Enviar-Orden "salir"
    for ($i = 0; $i -lt 15; $i++) {
        if (-not (En-Marcha)) { return }
        Start-Sleep -Milliseconds 200
    }
    $p = [int](Get-Content $ArchivoPid -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($p) { Stop-Process -Id $p -Force -ErrorAction SilentlyContinue }
    Remove-Item -Force -ErrorAction SilentlyContinue $ArchivoPid, $ArchivoPuerto
}

function Iniciar-Servicio {
    if (En-Marcha) {
        Write-Host "Apolo ya está en marcha (PID $(Get-Content $ArchivoPid))."
        return
    }
    New-Item -ItemType Directory -Force -Path $Datos | Out-Null
    Add-Content -Path $Log -Value "--- inicio $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') en Windows ---"
    Start-Process -FilePath $Python -ArgumentList "-u", "-m", "asistente", "--servicio" `
        -WorkingDirectory $Proyecto -WindowStyle Hidden `
        -RedirectStandardOutput "$Datos\servicio.out.log" -RedirectStandardError "$Datos\servicio.err.log"
    for ($i = 0; $i -lt 15; $i++) {
        Start-Sleep -Milliseconds 300
        if (En-Marcha) { break }
    }
    if (En-Marcha) {
        Write-Host "Apolo iniciado en segundo plano. Atajos: Alt+Espacio (hablar) | Alt+Shift+Espacio (chat)."
    } else {
        Write-Host "Apolo arrancando... revisa $Datos\servicio.err.log si no aparece."
    }
}

switch ($Accion) {
    "iniciar"   { Iniciar-Servicio }
    "detener"   { Detener-Servicio; Write-Host "Detenido." }
    "reiniciar" { Detener-Servicio; Iniciar-Servicio }
    "estado"    {
        if (En-Marcha) {
            Write-Host "En marcha (PID $(Get-Content $ArchivoPid))"
        } else {
            Write-Host "Detenido"
        }
        Write-Host "Logs en: $Datos"
    }
}

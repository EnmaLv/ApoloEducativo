# Abre la ventana de chat de Apolo en Windows. Si el servicio no corre, lo inicia.
$Datos = Join-Path $env:LOCALAPPDATA "apolo"
$ArchivoPuerto = Join-Path $Datos "puerto"
if (-not (Test-Path $ArchivoPuerto)) {
    & (Join-Path $PSScriptRoot "servicio.ps1") iniciar
    Start-Sleep -Seconds 2
}
if (Test-Path $ArchivoPuerto) {
    $puerto = [int](Get-Content $ArchivoPuerto | Select-Object -First 1)
    try {
        $cli = New-Object System.Net.Sockets.TcpClient("127.0.0.1", $puerto)
        $bytes = [System.Text.Encoding]::UTF8.GetBytes("abrir_chat")
        $cli.GetStream().Write($bytes, 0, $bytes.Length)
        $cli.Close()
    } catch {}
}

# Tai goi Windows (@MODE@) roi cai.
& {
    $ErrorActionPreference = 'Stop'
    $dir = Join-Path $env:TEMP ('lht-' + [Guid]::NewGuid().ToString('N'))
    try {
        $me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
        if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Hay mo PowerShell bang "Run as administrator" roi dan lai lenh.' }
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        New-Item -ItemType Directory -Force $dir | Out-Null
        icacls $dir /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' | Out-Null
        Invoke-WebRequest -UseBasicParsing '@URL@/punch/-/i/@CODE@/LHT-Windows-@MODE@.zip' -OutFile "$dir\package.zip"
        Expand-Archive -LiteralPath "$dir\package.zip" -DestinationPath $dir
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$dir\LHT\Install.ps1"
    } catch { Write-Host "LOI: $($_.Exception.Message)" -ForegroundColor Red }
    finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
}

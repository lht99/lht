# Installs LHTunnel for real: with the PowerShell command and with the .zip, as client and as gateway, and removes it again.
# Only for a computer that is thrown away afterwards. Needs an administrator.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ProgressPreference = 'SilentlyContinue'
$repo = Split-Path -Parent $PSScriptRoot
$work = Join-Path $env:TEMP ('lht-test-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $work | Out-Null
$wg = Join-Path $env:ProgramFiles 'WireGuard\wg.exe'
$script:step = ''
function Step($text) { $script:step = $text; Write-Host "== $(Get-Date -Format T) $text" }
function Check($what, [bool]$good) { if (-not $good) { throw "NOT TRUE: $what" }; Write-Host "   ok: $what" }
function Wait-For($what, $seconds, [scriptblock]$test) {
    $end = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $end) { try { if (& $test) { Write-Host "   ok: $what"; return } } catch { }; Start-Sleep 1 }
    throw "GAVE UP: $what"
}
function Ask($path) { Invoke-RestMethod -TimeoutSec 20 "https://punch.example.com/test/$path" }
function Page($path) { Invoke-RestMethod -TimeoutSec 90 -Method Post -Headers @{ Origin = 'http://127.0.0.1:44360' } -Body '{}' "http://127.0.0.1:44360/api/$path" }
function Tunnels { "$(& $wg show interfaces)" -split '\s+' }
function Gone {
    Check 'task removed' (-not (Get-ScheduledTask | Where-Object TaskName -eq 'LHT'))
    Check 'tunnel removed' (-not (Get-Service 'WireGuardTunnel$lht' -ErrorAction SilentlyContinue))
    Check 'data removed' (-not (Test-Path "$env:ProgramData\LHT"))
    Check 'program removed' (-not (Test-Path "$env:ProgramFiles\LHT\program"))
    Check 'firewall rules removed' (-not (Get-NetFirewallRule -DisplayName 'LHTunnel lht*' -ErrorAction SilentlyContinue))
}
function Remove-All { 'GO' | powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$env:ProgramFiles\LHT\Uninstall.ps1" -RemoveData | Out-Host; Start-Sleep 3 }
try {
    Step 'WireGuard'
    if (-not (Test-Path $wg)) {
        $setup = Join-Path $work 'wireguard-installer.exe'
        Invoke-WebRequest -UseBasicParsing 'https://download.wireguard.com/windows-client/wireguard-installer.exe' -OutFile $setup
        Check 'signed by WireGuard' ((Get-AuthenticodeSignature $setup).Status -eq 'Valid' -and (Get-AuthenticodeSignature $setup).SignerCertificate.Subject -like '*WireGuard*')
        Start-Process $setup -Wait
    }
    Wait-For 'WireGuard is there' 60 { Test-Path $wg }

    Step 'Gateway for the test'
    $openssl = @(Get-ChildItem "$env:ProgramFiles\Git\*\bin\openssl.exe", "$env:ProgramFiles\Git\usr\bin\openssl.exe" -ErrorAction SilentlyContinue)[0].FullName
    Set-Content "$work\ssl.cnf" -Encoding ASCII -Value '[req]', 'distinguished_name=n', 'x509_extensions=x', 'prompt=no', '[n]', 'CN=punch.example.com', '[x]', 'subjectAltName=DNS:punch.example.com', 'basicConstraints=critical,CA:TRUE'
    $ErrorActionPreference = 'Continue'
    & $openssl req -x509 -newkey rsa:2048 -nodes -days 2 -config "$work\ssl.cnf" -keyout "$work\key.pem" -out "$work\cert.pem" 2>$null
    $ErrorActionPreference = 'Stop'
    [void](Import-Certificate "$work\cert.pem" -CertStoreLocation Cert:\LocalMachine\Root)
    $address = (Get-NetIPAddress -AddressFamily IPv4 -InterfaceIndex (Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Sort-Object { $_.RouteMetric + $_.InterfaceMetric } | Select-Object -First 1).ifIndex | Select-Object -First 1).IPAddress
    Add-Content "$env:SystemRoot\System32\drivers\etc\hosts" "`r`n$address punch.example.com"
    $python = (Get-Command python.exe).Source
    $server = Start-Process $python -ArgumentList '-X', 'utf8', '-u', "`"$repo\tests\windows_gateway.py`"", "`"$work\gw`"", "`"$work\cert.pem`"", "`"$work\key.pem`"" -PassThru -NoNewWindow -RedirectStandardOutput "$work\gw.out" -RedirectStandardError "$work\gw.log"
    Wait-For 'gateway answers' 60 { (Invoke-RestMethod 'https://punch.example.com/healthz').ok }
    $links = Ask 'new'
    Invoke-WebRequest -UseBasicParsing "https://punch.example.com$($links.client.windows_file)" -OutFile "$work\client.zip"

    Step 'Client with the PowerShell command'
    powershell.exe -NoProfile -ExecutionPolicy Bypass -Command $links.client.windows | Out-Host
    Wait-For 'page of the client' 30 { (Page 'status').registered }
    Wait-For 'connected with a real handshake' 90 { (Page 'status').connected }
    Wait-For 'ping through the tunnel' 30 { Test-Connection 10.88.88.1 -Count 1 -Quiet }
    $me = (Ask 'status').clients | Where-Object name -eq 'pc'
    Check 'gateway sees the client' ($me.agent -and $me.handshake -gt 0)
    Check 'task runs as SYSTEM' ((Get-ScheduledTask LHT).Principal.UserId -eq 'SYSTEM' -and (Get-ScheduledTask LHT).State -eq 'Running')
    $acl = (Get-Acl "$env:ProgramData\LHT").Access.IdentityReference.Value
    Check "only SYSTEM and administrators may read the keys ($($acl -join ', '))" (-not ($acl | Where-Object { $_ -notmatch 'SYSTEM$|Administrators$' }))
    $plain = Get-ChildItem "$env:ProgramData\LHT" -Recurse -File | Where-Object { Select-String -LiteralPath $_.FullName -Pattern 'PrivateKey\s*=|"private_key"\s*:|"token"\s*:' -Quiet }
    Check "no key in plain text ($($plain.Name -join ', '))" (-not $plain)

    Step 'The page only obeys itself'
    foreach ($origin in 'https://evil.example', 'http://127.0.0.1:1', 'null') {
        $code = 0; try { Invoke-RestMethod -Method Post -Headers @{ Origin = $origin } -Body '{}' 'http://127.0.0.1:44360/api/off' } catch { $code = [int]$_.Exception.Response.StatusCode }
        Check "refused for $origin" ($code -eq 403)
    }

    Step 'Off and on'
    [void](Page 'off'); Check 'tunnel is down' ('lht' -notin (Tunnels))
    [void](Page 'on'); Wait-For 'connected again' 90 { (Page 'status').connected }

    Step 'The program starts again, as after a reboot'
    Stop-ScheduledTask LHT; Start-Sleep 3; Start-ScheduledTask LHT
    Wait-For 'connected again' 90 { (Page 'status').connected }

    Step 'Upgrade with Install.cmd of the .zip: the client stays the same'
    $before = (Page 'status').address
    Expand-Archive "$work\client.zip" "$work\client"
    '' | cmd.exe /c "$work\client\LHT\Install.cmd" | Out-Host
    Wait-For 'connected again' 90 { (Page 'status').connected }
    Check 'same address' ((Page 'status').address -eq $before)

    Step 'Removed on the gateway: the tunnel goes away'
    [void](Ask 'remove')
    Wait-For 'tunnel is down' 200 { 'lht' -notin (Tunnels) }

    Step 'Uninstall'
    Remove-All; Gone

    Step 'Client with Install.cmd of the .zip'
    $links = Ask 'new'
    Invoke-WebRequest -UseBasicParsing "https://punch.example.com$($links.client.windows_file)" -OutFile "$work\second.zip"
    Expand-Archive "$work\second.zip" "$work\second"
    '' | cmd.exe /c "$work\second\LHT\Install.cmd" | Out-Host
    Wait-For 'connected with a real handshake' 90 { (Page 'status').connected }
    Remove-All; Gone

    Step 'Gateway with the PowerShell command'
    & "$env:ProgramFiles\WireGuard\wireguard.exe" /uninstalltunnelservice gwtest | Out-Null  # It has the same addresses as a new gateway.
    Wait-For 'the other tunnel is gone' 30 { 'gwtest' -notin (Tunnels) }
    powershell.exe -NoProfile -ExecutionPolicy Bypass -Command $links.gateway.windows | Tee-Object -Variable shown | Out-Host
    Check 'gateway answers' ((Invoke-RestMethod 'http://127.0.0.1:3344/healthz').ok)
    Check 'tunnel is up' ('lht' -in (Tunnels))
    $code = [regex]::Match("$shown", '#ma=(\d{8})').Groups[1].Value
    Check 'code for the account was shown' ($code.Length -eq 8)
    $headers = @{ Origin = 'https://gw2.example.com'; 'CF-Connecting-IP' = '8.8.4.4' }
    $answer = Invoke-WebRequest -UseBasicParsing -Method Post -Headers $headers -Body (@{ username = 'admin'; code = $code; password = 'only for this test' } | ConvertTo-Json) 'http://127.0.0.1:3344/api/create-password'
    $name, $value = ($answer.Headers['Set-Cookie'] -split ';')[0] -split '=', 2  # PowerShell leaves out a Cookie header.
    $session = New-Object Microsoft.PowerShell.Commands.WebRequestSession
    $session.Cookies.Add((New-Object System.Net.Cookie($name, $value, '/', '127.0.0.1')))
    $phone = Invoke-RestMethod -WebSession $session -Method Post -Headers $headers -Body '{"name":""}' 'http://127.0.0.1:3344/api/phone'
    Check 'a phone was added' ($phone.name -eq 'lht_tunnel_2' -and "$(& $wg show lht peers)".Length -eq 44)
    Get-Content "$env:ProgramData\LHT\logs\agent.log" -Encoding UTF8 | Select-String 'NAT' | Select-Object -Last 1 | Out-Host
    Stop-ScheduledTask LHT; Start-Sleep 3; Start-ScheduledTask LHT
    Wait-For 'gateway answers after a restart' 60 { (Invoke-RestMethod 'http://127.0.0.1:3344/healthz').ok }
    Check 'the phone is still there' ("$(& $wg show lht peers)".Length -eq 44)
    Remove-All; Gone
    Write-Host 'ALL GOOD'
} catch {
    Write-Host "FAILED at: $script:step"; Write-Host $_.Exception.Message; Write-Host $_.ScriptStackTrace
    foreach ($file in "$work\gw.log", "$env:ProgramData\LHT\logs\agent.log", "$env:TEMP\lht-install.log") { if (Test-Path $file) { Write-Host "-- $file"; Get-Content $file -Encoding UTF8 -Tail 18 | Out-Host } }
    exit 1
} finally { if ($server) { Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue } }

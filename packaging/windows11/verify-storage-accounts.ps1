param([Parameter(Mandatory=$true)][string]$Python)
$ErrorActionPreference = 'Stop'

# This script is run only on a disposable CI VM. All artifacts are synthetic.
$name = 'jmhzp' + [Guid]::NewGuid().ToString('N').Substring(0, 10)
$fixture = Join-Path $env:PUBLIC ('JMHZ-Account-Test-' + [Guid]::NewGuid().ToString('N'))
$createdUser = $false
try {
    New-Item -ItemType Directory -Path $fixture | Out-Null
    icacls.exe $fixture /grant '*S-1-5-32-545:(OI)(CI)(RX)' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Synthetic fixture ACL setup failed.' }
    $prepare = @'
import pathlib, secrets, shutil, sys
from app.core.encrypted_workspace import LOCAL_KEY, initialize_workspace

folder = pathlib.Path(sys.argv[1])
vault = initialize_workspace(folder / "data", folder / "exports", folder / "recovery.jmhzkey", secrets.token_urlsafe(24))
vault.register("Synthetic ACL", "00000001", "0000000001")
exported = vault.export_file("synthetic.xml", b"<synthetic>ACL test</synthetic>")
(folder / "export-path.txt").write_text(str(exported.relative_to(folder)), encoding="utf-8")
shutil.copyfile(vault.root / LOCAL_KEY, folder / "account-test.dpapi")
'@
    & $Python -c $prepare $fixture
    if ($LASTEXITCODE -ne 0) { throw 'Synthetic encrypted workspace preparation failed.' }
    $probe = Join-Path $fixture 'probe.ps1'
    @'
$ErrorActionPreference = 'Stop'
function Test-Denied([string]$Path) {
    try { [void][IO.File]::ReadAllBytes($Path); return $false }
    catch {
        $errorCause = $_.Exception
        while ($null -ne $errorCause) {
            if ($errorCause -is [UnauthorizedAccessException]) { return $true }
            $errorCause = $errorCause.InnerException
        }
        throw
    }
}
Add-Type -AssemblyName System.Security
$blob = [IO.File]::ReadAllBytes((Join-Path $PSScriptRoot 'account-test.dpapi'))
$xml = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'export-path.txt'))
if (-not (Test-Denied (Join-Path $PSScriptRoot 'data/encrypted-v1/registry.sqlite3'))) { exit 11 }
if (-not (Test-Denied (Join-Path $PSScriptRoot $xml))) { exit 12 }
try {
    [byte[]]$payload = $blob[10..($blob.Length - 1)]
    $entropy = [Text.Encoding]::ASCII.GetBytes('JMHZ Converter encrypted workspace v1')
    [void][Security.Cryptography.ProtectedData]::Unprotect($payload, $entropy, 'CurrentUser')
    exit 13
} catch {
    $errorCause = $_.Exception
    while ($null -ne $errorCause) {
        if ($errorCause -is [Security.Cryptography.CryptographicException]) { exit 0 }
        $errorCause = $errorCause.InnerException
    }
    exit 14
}
'@ | Set-Content -LiteralPath $probe -Encoding UTF8

    $password = ConvertTo-SecureString (([Guid]::NewGuid().ToString('N')) + 'aA7!') -AsPlainText -Force
    $account = New-LocalUser -Name $name -Password $password
    $createdUser = $true
    $usersGroup = [Security.Principal.SecurityIdentifier]'S-1-5-32-545'
    if (-not (Get-LocalGroupMember -SID $usersGroup | Where-Object { $_.SID -eq $account.SID })) {
        Add-LocalGroupMember -SID $usersGroup -Member $account
    }
    Start-Service seclogon
    $credential = [Management.Automation.PSCredential]::new("$env:COMPUTERNAME\$name", $password)
    $windowsPS = Join-Path $env:SystemRoot 'System32/WindowsPowerShell/v1.0/powershell.exe'
    $process = Start-Process -FilePath $windowsPS -Credential $credential -LoadUserProfile -WorkingDirectory $env:SystemRoot -ArgumentList ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}"' -f $probe) -Wait -PassThru
    if ($process.ExitCode -ne 0) { throw ("Second-account storage test failed ({0})." -f $process.ExitCode) }
    Write-Output 'A separate standard account could read the shared control files, but neither the protected database nor XML, and could not unwrap the DPAPI key.'
} finally {
    if ($createdUser) { Remove-LocalUser -Name $name }
    if (Test-Path -LiteralPath $fixture) { Remove-Item -LiteralPath $fixture -Recurse -Force }
}

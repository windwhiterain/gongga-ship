#Requires -Version 5.1
<#
.SYNOPSIS
  Create or remove the local account a Gongga mode's channels run as.

.DESCRIPTION
  Reads nothing: the caller resolves the account from the home's config and passes
  it here. Unelevated setup/removal re-launch this script with RunAs and exit with
  the child's code. -Check never elevates and never changes anything.

  The one file this script deliberately protects is the password file: its DACL is
  the invoking user, SYSTEM and Administrators alone, inheritance off, so the
  account it logs on cannot read how. The source SSH key is never touched: the
  home grant skips .ssh, which then receives a read-only grant of its own. With
  -Ssh copy the account gets its own copy of that key (owned by the account, so
  OpenSSH accepts it) and a Match User block in the machine's client config.

.PARAMETER Check
  Print JSON describing what setup would do, then exit 0.

.PARAMETER Remove
  Remove the user, password file, rights, stamp, and the ssh copy and its config
  block when one was made. The source key is not touched.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('no-del-home', 'read')]
    [string] $Mode,

    [Parameter(Mandatory = $true)]
    [string] $User,

    [Parameter(Mandatory = $true)]
    [string] $PasswordFile,

    [Parameter(Mandatory = $true)]
    [string] $GonggaHome,

    [ValidateSet('none', 'copy')]
    [string] $Ssh = 'copy',

    [switch] $Check,

    [switch] $Remove
)

$ErrorActionPreference = 'Stop'
$ScriptVersion = 1
$ExecDir = Join-Path $GonggaHome 'exec'
$Stamp = Join-Path $ExecDir ('setup-{0}.json' -f $Mode)
$Failure = $Stamp + '.error'
$SshDir = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.ssh'
$SshSource = Join-Path $SshDir 'id_ed25519'
$SshKey = Join-Path $SshDir ('id_ed25519_{0}' -f $Mode)
$SystemConfig = Join-Path $env:ProgramData 'ssh\ssh_config'
if (-not [System.IO.Path]::IsPathRooted($PasswordFile)) {
    $PasswordFile = Join-Path $GonggaHome $PasswordFile
}

function Test-Elevated {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-User {
    param([string] $Name)
    try {
        return $null -ne (Get-LocalUser -Name $Name -ErrorAction Stop)
    } catch {
        & cmd /c ('net user "{0}" >nul 2>nul' -f $Name.Replace('"', ''))
        return $LASTEXITCODE -eq 0
    }
}

function Invoke-Icacls {
    param([string[]] $Arguments, [switch] $Lenient)
    $said = & icacls @Arguments 2>&1
    if ($LASTEXITCODE -ne 0 -and -not $Lenient) {
        throw ('icacls {0} failed ({1}): {2}' -f ($Arguments -join ' '), $LASTEXITCODE, ($said -join ' '))
    }
}

function New-Password {
    $alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
    $bytes = New-Object byte[] 32
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $chars = New-Object char[] 32
    for ($i = 0; $i -lt $bytes.Length; $i++) {
        $chars[$i] = $alphabet[$bytes[$i] % $alphabet.Length]
    }
    return -join $chars
}

function Set-UserPassword {
    param([string] $Text)
    try {
        $secure = ConvertTo-SecureString $Text -AsPlainText -Force
        Set-LocalUser -Name $User -Password $secure -ErrorAction Stop
    } catch {
        & net user $User $Text | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw ('could not set the password of {0}: {1}' -f $User, $_.Exception.Message)
        }
    }
}

function New-GonggaUser {
    $password = New-Password
    try {
        $secure = ConvertTo-SecureString $password -AsPlainText -Force
        New-LocalUser -Name $User -Password $secure -PasswordNeverExpires -AccountNeverExpires `
            -UserMayNotChangePassword -ErrorAction Stop | Out-Null
    } catch {
        & net user $User $password /add /expires:never | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw ('could not create local user {0}: {1}' -f $User, $_.Exception.Message)
        }
    }
    # New-LocalUser puts the account in no group; Users carries the right to log on.
    $users = Get-LocalGroup -SID 'S-1-5-32-545' -ErrorAction SilentlyContinue
    if ($null -ne $users) {
        Add-LocalGroupMember -Group $users -Member $User -ErrorAction SilentlyContinue
    }
    return $password
}

function Grant-Profile {
    param([string] $Grant)
    $profile = [Environment]::GetFolderPath('UserProfile')
    Invoke-Icacls @($profile, '/grant:r', ('{0}:{1}' -f $User, $Grant), '/C')
    Get-ChildItem -LiteralPath $profile -Force -ErrorAction SilentlyContinue |
        Where-Object {
            $_.Name -ne '.ssh' -and
            -not ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -and
            # no-del-home keeps its delete exceptions below; a blanket grant here
            # would replace .cargo's (M) with the mode's (RX,W).
            -not ($Mode -eq 'no-del-home' -and $_.Name -eq '.cargo')
        } |
        ForEach-Object {
            Invoke-Icacls @($_.FullName, '/grant:r', ('{0}:{1}' -f $User, $Grant), '/C') -Lenient
        }
    if ($Mode -eq 'no-del-home') {
        # The same three exceptions the default account has: a build/tool cleans
        # its own cache and temp files, which the "never delete" rule would block.
        foreach ($relative in @('.cargo', 'AppData\Local\Temp', 'AppData\Local\mbx')) {
            $path = Join-Path $profile $relative
            if (Test-Path -LiteralPath $path) {
                Invoke-Icacls @($path, '/grant:r', ('{0}:(OI)(CI)(M)' -f $User), '/C') -Lenient
            }
        }
    }
}

function Grant-SshDirectory {
    $ssh = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.ssh'
    if (Test-Path -LiteralPath $ssh) {
        Invoke-Icacls @($ssh, '/grant:r', ('{0}:(OI)(CI)(R)' -f $User), '/C')
    }
}

<#
The ssh copy is the operator's explicit delegation: the account gets its own copy
of the same private key, owned by the account so OpenSSH accepts it, plus a
`Match User` block in the machine's client config. The source key is not changed,
and the copy is not a link: one file has one owner and one DACL, and OpenSSH
refuses a key another account can read. `-Remove` deletes the copy and the block.

The system config is shared; the block is marked and replaced as one unit so two
modes' copies can coexist.
#>
function Set-SshConfig {
    $begin = '# gongga exec-setup: {0}' -f $User
    $end = '# end gongga exec-setup: {0}' -f $User
    $lines = @()
    if (Test-Path -LiteralPath $SystemConfig) {
        $lines = Get-Content -LiteralPath $SystemConfig
    }
    $out = New-Object System.Collections.Generic.List[string]
    $inside = $false
    foreach ($line in $lines) {
        if ($line.Trim() -eq $begin) { $inside = $true; continue }
        if ($inside) {
            if ($line.Trim() -eq $end) { $inside = $false }
            continue
        }
        $out.Add($line)
    }
    if ($out.Count -gt 0 -and $out[$out.Count - 1].Trim() -ne '') { $out.Add('') }
    $out.Add($begin)
    $out.Add(('Match User {0}' -f $User))
    $out.Add(('    IdentityFile {0}' -f ($SshKey -replace '\\', '/')))
    $out.Add('    IdentitiesOnly yes')
    $out.Add($end)
    $parent = Split-Path -Parent $SystemConfig
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    [System.IO.File]::WriteAllText($SystemConfig, (($out -join "`r`n") + "`r`n"),
        (New-Object System.Text.UTF8Encoding($false)))
}

function Remove-SshConfig {
    if (-not (Test-Path -LiteralPath $SystemConfig)) { return }
    $begin = '# gongga exec-setup: {0}' -f $User
    $end = '# end gongga exec-setup: {0}' -f $User
    $out = New-Object System.Collections.Generic.List[string]
    $inside = $false
    foreach ($line in (Get-Content -LiteralPath $SystemConfig)) {
        if ($line.Trim() -eq $begin) { $inside = $true; continue }
        if ($inside) {
            if ($line.Trim() -eq $end) { $inside = $false }
            continue
        }
        $out.Add($line)
    }
    $text = ($out -join "`r`n").TrimEnd()
    if ($text.Length -eq 0) {
        Remove-Item -LiteralPath $SystemConfig -Force -ErrorAction SilentlyContinue
    } else {
        [System.IO.File]::WriteAllText($SystemConfig, ($text + "`r`n"),
            (New-Object System.Text.UTF8Encoding($false)))
    }
}

function Remove-SshCopyFile {
    if (-not (Test-Path -LiteralPath $SshKey)) {
        return
    }
    try {
        Remove-Item -LiteralPath $SshKey -Force -ErrorAction Stop
        return
    } catch {
        # An earlier try left the copy owned by the account with no ACE for the
        # administrator's filtered token; take it back from the elevated process and
        # let it inherit the directory's ACL again, then delete it.
        & takeown /f $SshKey /a | Out-Null
        & icacls $SshKey /reset | Out-Null
        Remove-Item -LiteralPath $SshKey -Force -ErrorAction Stop
    }
}

function Copy-SshKey {
    if (-not (Test-Path -LiteralPath $SshSource)) {
        # The source key is the operator's, not this skill's: a machine without one
        # still gets its account, and a later re-run (or a key added) makes the copy.
        Write-Warning ('ssh = "copy": no key at {0}; the account is made without one' -f $SshSource)
        return
    }
    if (-not (Test-Path -LiteralPath $SshDir)) {
        New-Item -ItemType Directory -Path $SshDir -Force | Out-Null
    }
    Remove-SshCopyFile
    Copy-Item -LiteralPath $SshSource -Destination $SshKey -Force
    Invoke-Icacls @($SshKey, '/setowner', $User, '/C')
    Invoke-Icacls @($SshKey, '/inheritance:r')
    Invoke-Icacls @($SshKey, '/grant:r', ('{0}:(R)' -f $User),
        '*S-1-5-18:(F)', '*S-1-5-32-544:(F)')
    Set-SshConfig
}

function Remove-SshKey {
    Remove-SshCopyFile
    Remove-SshConfig
}

function Protect-PasswordFile {
    if (-not (Test-Path -LiteralPath $PasswordFile)) {
        return
    }
    $owner = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    Invoke-Icacls @($PasswordFile, '/inheritance:r')
    Invoke-Icacls @($PasswordFile, '/remove:g', $User, '/C')
    Invoke-Icacls @($PasswordFile, '/grant:r',
        ('{0}:(R,W)' -f $owner), '*S-1-5-18:(F)', '*S-1-5-32-544:(F)')
}

function Remove-Rights {
    $profile = [Environment]::GetFolderPath('UserProfile')
    Invoke-Icacls @($profile, '/remove:g', $User, '/C')
    Get-ChildItem -LiteralPath $profile -Force -ErrorAction SilentlyContinue |
        Where-Object {
            $_.Name -ne '.ssh' -and
            -not ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint)
        } |
        ForEach-Object {
            Invoke-Icacls @($_.FullName, '/remove:g', $User, '/C') -Lenient
        }
    if ($Mode -eq 'no-del-home') {
        foreach ($relative in @('.cargo', 'AppData\Local\Temp', 'AppData\Local\mbx')) {
            $path = Join-Path $profile $relative
            if (Test-Path -LiteralPath $path) {
                Invoke-Icacls @($path, '/remove:g', $User, '/C') -Lenient
            }
        }
    }
    $ssh = Join-Path $profile '.ssh'
    if (Test-Path -LiteralPath $ssh) {
        Invoke-Icacls @($ssh, '/remove:g', $User, '/C')
    }
    if (Test-Path -LiteralPath $GonggaHome) {
        Invoke-Icacls @($GonggaHome, '/remove:g', $User, '/C')
    }
}

function Write-Stamp {
    if (-not (Test-Path -LiteralPath $ExecDir)) {
        New-Item -ItemType Directory -Path $ExecDir -Force | Out-Null
    }
    $record = [ordered]@{
        user           = $User
        mode           = $Mode
        password_file  = $PasswordFile
        ssh            = $Ssh
        ssh_key        = (Test-Path -LiteralPath $SshKey)
        created_at     = (Get-Date).ToUniversalTime().ToString('o')
        script_version = $ScriptVersion
    }
    $text = $record | ConvertTo-Json -Compress
    [System.IO.File]::WriteAllText($Stamp, $text, (New-Object System.Text.UTF8Encoding($false)))
    Remove-Item -LiteralPath $Failure -Force -ErrorAction SilentlyContinue
}

function Write-Failure {
    param([string] $Message)
    try {
        if (-not (Test-Path -LiteralPath $ExecDir)) {
            New-Item -ItemType Directory -Path $ExecDir -Force | Out-Null
        }
        [System.IO.File]::WriteAllText($Failure, $Message, (New-Object System.Text.UTF8Encoding($false)))
    } catch {
        # A failure to record the failure is not the one that matters.
    }
}

function Test-PasswordFile {
    if (-not (Test-Path -LiteralPath $PasswordFile)) {
        return $false
    }
    return (Get-Item -LiteralPath $PasswordFile).Length -gt 0
}

function Get-Actions {
    $actions = @()
    if (-not (Test-User $User)) {
        $actions += ('create local user {0}' -f $User)
    } elseif (-not (Test-PasswordFile)) {
        $actions += ('reset the password of {0}' -f $User)
    }
    if (-not (Test-PasswordFile)) {
        $actions += ('write {0}' -f $PasswordFile)
    }
    $grant = if ($Mode -eq 'no-del-home') { '(OI)(CI)(RX,W)' } else { '(OI)(CI)(RX)' }
    $actions += ('grant {0} {1} over {2}' -f $User, $grant, [Environment]::GetFolderPath('UserProfile'))
    $actions += ('grant {0} (OI)(CI)(RX) over {1}' -f $User, $GonggaHome)
    $actions += ('write {0}' -f $Stamp)
    if ($Ssh -eq 'copy') {
        if (Test-Path -LiteralPath $SshSource) {
            $actions += ('copy {0} to {1}, owned by {2}' -f $SshSource, $SshKey, $User)
            $actions += ('add Match User {0} to {1}' -f $User, $SystemConfig)
        } else {
            $actions += ('ssh = "copy": no key at {0}; skipped' -f $SshSource)
        }
    }
    return $actions
}

if ($Check) {
    $answer = [ordered]@{
        check          = $true
        mode           = $Mode
        user           = $User
        user_exists    = (Test-User $User)
        password_file  = $PasswordFile
        password_exists = (Test-Path -LiteralPath $PasswordFile)
        password_usable = (Test-PasswordFile)
        stamp_exists   = (Test-Path -LiteralPath $Stamp)
        ssh            = $Ssh
        elevated       = (Test-Elevated)
        actions        = (Get-Actions)
    }
    $answer | ConvertTo-Json -Compress -Depth 4
    exit 0
}

if (-not (Test-Elevated)) {
    $arguments = @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath,
        '-Mode', $Mode, '-User', $User,
        '-PasswordFile', $PasswordFile, '-GonggaHome', $GonggaHome,
        '-Ssh', $Ssh
    )
    if ($Remove) {
        $arguments += '-Remove'
    }
    try {
        # A string[] here, not a pre-joined string: Start-Process passes each element
        # as its own word. A joined string arrives as one argument, and powershell
        # opens an interactive console instead of running the script.
        $child = Start-Process powershell -Verb RunAs -Wait -PassThru -ArgumentList $arguments
        exit $child.ExitCode
    } catch {
        Write-Failure ('elevation was declined: {0}' -f $_.Exception.Message)
        [Console]::Error.WriteLine(('elevation was declined: {0}' -f $_.Exception.Message))
        exit 1
    }
}

try {
    if ($Remove) {
        # Always: a copy or block left by an earlier ssh = "copy" is this mode's
        # to take back, even if the config no longer states it.
        Remove-SshKey
        Remove-Rights
        foreach ($path in @($PasswordFile, $Stamp, $Failure)) {
            Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
        }
        if (Test-User $User) {
            try {
                Remove-LocalUser -Name $User -ErrorAction Stop
            } catch {
                & net user $User /delete | Out-Null
                if ($LASTEXITCODE -ne 0) {
                    throw ('could not remove local user {0}: {1}' -f $User, $_.Exception.Message)
                }
            }
        }
        [ordered]@{ ok = $true; mode = $Mode; user = $User; removed = $true } | ConvertTo-Json -Compress
        exit 0
    }

    $password = $null
    if (-not (Test-User $User)) {
        $password = New-GonggaUser
    } elseif (-not (Test-PasswordFile)) {
        $password = New-Password
        Set-UserPassword $password
    }

    $grant = if ($Mode -eq 'no-del-home') { '(OI)(CI)(RX,W)' } else { '(OI)(CI)(RX)' }
    Grant-Profile $grant
    if (Test-Path -LiteralPath $GonggaHome) {
        Invoke-Icacls @($GonggaHome, '/grant:r', ('{0}:(OI)(CI)(RX)' -f $User), '/C')
    }
    Grant-SshDirectory
    if ($Ssh -eq 'copy') { Copy-SshKey }

    if ($null -ne $password) {
        $parent = Split-Path -Parent $PasswordFile
        if (-not (Test-Path -LiteralPath $parent)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
        [System.IO.File]::WriteAllText($PasswordFile, $password, (New-Object System.Text.UTF8Encoding($false)))
    }
    Protect-PasswordFile
    Write-Stamp

    [ordered]@{ ok = $true; mode = $Mode; user = $User; created = ($null -ne $password) } | ConvertTo-Json -Compress
    exit 0
} catch {
    Write-Failure $_.Exception.Message
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}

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
  OpenSSH accepts it), the account's own SSH config and known_hosts, and a Match
  User block in the machine's client config.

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

    # Set by the unelevated parent for the child it elevates: hide the child's own
    # console window as soon as this script runs. A visible one is a window the
    # operator closes, which kills the setup with STATUS_CONTROL_C_EXIT.
    [switch] $Windowless,

    [switch] $Check,

    [switch] $Remove
)

$ErrorActionPreference = 'Stop'
$ScriptVersion = 2
$ExecDir = Join-Path $GonggaHome 'exec'
$Stamp = Join-Path $ExecDir ('setup-{0}.json' -f $Mode)
$Failure = $Stamp + '.error'
$SshDir = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.ssh'
$SshSource = Join-Path $SshDir 'id_ed25519'
$SshKey = Join-Path $SshDir ('id_ed25519_{0}' -f $Mode)
$SshConfig = Join-Path $SshDir 'config'
$SshKnownHosts = Join-Path $SshDir 'known_hosts'
$SystemConfig = Join-Path $env:ProgramData 'ssh\ssh_config'
if (-not [System.IO.Path]::IsPathRooted($PasswordFile)) {
    $PasswordFile = Join-Path $GonggaHome $PasswordFile
}

function Test-Elevated {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Invoke-Elevated {
    # ShellExecuteEx, not Start-Process: it gives us the elevated child's handle to
    # wait on, and elevation-declined comes back as a Win32 message.
    param([string] $Arguments)

    if (-not ('Gongga.Shell' -as [type])) {
        Add-Type -Namespace Gongga -Name Shell -MemberDefinition @'
[System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential, CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
public struct SHELLEXECUTEINFO
{
    public int cbSize;
    public uint fMask;
    public System.IntPtr hwnd;
    public string lpVerb;
    public string lpFile;
    public string lpParameters;
    public string lpDirectory;
    public int nShow;
    public System.IntPtr hInstApp;
    public System.IntPtr lpIDList;
    public string lpClass;
    public System.IntPtr hkeyClass;
    public uint dwHotKey;
    public System.IntPtr hIcon;
    public System.IntPtr hProcess;
}

[System.Runtime.InteropServices.DllImport("shell32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode, SetLastError = true)]
public static extern bool ShellExecuteEx(ref SHELLEXECUTEINFO info);

[System.Runtime.InteropServices.DllImport("kernel32.dll", SetLastError = true)]
public static extern uint WaitForSingleObject(System.IntPtr handle, uint milliseconds);

[System.Runtime.InteropServices.DllImport("kernel32.dll", SetLastError = true)]
public static extern bool GetExitCodeProcess(System.IntPtr process, out uint code);

[System.Runtime.InteropServices.DllImport("kernel32.dll", SetLastError = true)]
public static extern bool CloseHandle(System.IntPtr handle);
'@
    }

    $info = New-Object 'Gongga.Shell+SHELLEXECUTEINFO'
    $info.cbSize = [System.Runtime.InteropServices.Marshal]::SizeOf($info)
    # SEE_MASK_NOCLOSEPROCESS (0x40) keeps the handle to wait on;
    # SEE_MASK_NO_CONSOLE (0x8000) starts the child without a console window.
    $info.fMask = 0x8040
    $info.lpVerb = 'runas'
    $info.lpFile = (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe')
    $info.lpParameters = $Arguments
    $info.nShow = 1
    if (-not [Gongga.Shell]::ShellExecuteEx([ref] $info)) {
        $code = [System.Runtime.InteropServices.Marshal]::GetLastWin32Error()
        throw (New-Object System.ComponentModel.Win32Exception($code)).Message
    }
    if ($info.hProcess -eq [System.IntPtr]::Zero) {
        throw 'the elevated process was started but its handle was not returned'
    }
    try {
        # INFINITE: [uint32]::MaxValue, not 0xFFFFFFFF (PowerShell reads that as -1).
        [void] [Gongga.Shell]::WaitForSingleObject($info.hProcess, [uint32]::MaxValue)
        $exit = [uint32] 0
        if (-not [Gongga.Shell]::GetExitCodeProcess($info.hProcess, [ref] $exit)) {
            throw 'the elevated process ended and its exit code could not be read'
        }
        return $exit
    } finally {
        [void] [Gongga.Shell]::CloseHandle($info.hProcess)
    }
}

function Quote-Argument {
    param([string] $Value)
    return '"' + $Value.Replace('"', '\"') + '"'
}

function Hide-OwnConsole {
    if (-not ('Gongga.Console' -as [type])) {
        Add-Type -Namespace Gongga -Name Console -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("kernel32.dll")]
public static extern System.IntPtr GetConsoleWindow();

[System.Runtime.InteropServices.DllImport("user32.dll")]
public static extern bool ShowWindow(System.IntPtr window, int command);
'@
    }
    $window = [Gongga.Console]::GetConsoleWindow()
    if ($window -ne [System.IntPtr]::Zero) {
        [void] [Gongga.Console]::ShowWindow($window, 0)
    }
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

function Test-Grant {
    # An icacls grant of an inheritable ACE propagates over the whole subtree:
    # 115 s for this profile, 56 s more for AppData. A re-run on an object that
    # already carries that ACE must not pay for the same propagation again.
    param([string] $Path, [string] $Rights)
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if ($null -eq $item) { return $false }
    $account = Get-LocalUser -Name $User -ErrorAction SilentlyContinue
    if ($null -eq $account) { return $false }
    try { $acl = Get-Acl -LiteralPath $Path } catch { return $false }
    $wanted = [long] ([System.Security.AccessControl.FileSystemRights] $Rights)
    foreach ($rule in $acl.Access) {
        if ($rule.AccessControlType -ne 'Allow') { continue }
        try {
            $sid = $rule.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier])
        } catch {
            continue
        }
        if ($sid -ne $account.SID) { continue }
        # Equality, not containment: a broader ACE must be replaced (grant:r does),
        # and the home is narrowed from the profile's (RX,W) to (RX) right after.
        if (([long] $rule.FileSystemRights) -ne $wanted) { continue }
        if ($item.PSIsContainer) {
            $needed = [System.Security.AccessControl.InheritanceFlags] 'ContainerInherit, ObjectInherit'
            if ((([int] $rule.InheritanceFlags) -band ([int] $needed)) -ne [int] $needed) { continue }
            if ($rule.PropagationFlags -ne [System.Security.AccessControl.PropagationFlags] 'None') { continue }
        }
        return $true
    }
    return $false
}

function Grant {
    param([string] $Path, [string] $Rights, [string[]] $Arguments, [switch] $Lenient)
    if (Test-Grant -Path $Path -Rights $Rights) { return }
    Invoke-Icacls -Arguments $Arguments -Lenient:$Lenient
}

# Directories no channel program opens, and that hold no configuration, no
# credential, and no executable: chat history, game data, logs and caches only.
# Before the profile grant, inheritance is switched off on each
# (`/inheritance:d` turns what they inherit into explicit ACEs, so the user's own
# access is unchanged). The profile grant then skips their subtrees. Three rules
# bound the list: nothing that holds a directory on the server's PATH, nothing a
# build tool reads (.cargo, .rustup, AppData's pnpm/npm/uv/pdm/npm-cache/node-gyp/
# zig/pypa/mbx/Temp), and nothing that is an application's settings or
# credentials -- editor and agent-home directories such as Roaming\Code,
# Local\Zed, .trae-cn, .workbuddy, Roaming\TRAE SOLO and Roaming\mimocode stay
# out, because a channel may run those programs and they must find their config.
$CacheHoles = @(
    '.thumbnails',
    'xwechat_files',
    'AppData\LocalLow',
    'AppData\Local\NVIDIA Corporation', 'AppData\Local\Steam',
    'AppData\Local\Tencent',
    'AppData\Roaming\Image-Line', 'AppData\Roaming\NVIDIA',
    'AppData\Roaming\QQ', 'AppData\Roaming\QQEX', 'AppData\Roaming\Tencent',
    'AppData\Roaming\Thrive', 'AppData\Roaming\qq_guild'
)

function Set-CacheHoles {
    $profile = [Environment]::GetFolderPath('UserProfile')
    $account = Get-LocalUser -Name $User -ErrorAction SilentlyContinue
    # The account runs with this server's PATH, so a hole that contains a PATH
    # entry would take an executable away from it -- the list stays data, but a
    # machine that puts a bin under one of these keeps the directory.
    $pathDirs = @($env:Path -split ';' | Where-Object { $_ })
    foreach ($relative in $CacheHoles) {
        $path = Join-Path $profile $relative
        if (-not (Test-Path -LiteralPath $path)) { continue }
        $onPath = $false
        foreach ($dir in $pathDirs) {
            if ($dir -like ($path + '*')) { $onPath = $true; break }
        }
        if ($onPath) { continue }
        try { $acl = Get-Acl -LiteralPath $path } catch { continue }
        if (-not $acl.AreAccessRulesProtected) {
            Invoke-Icacls @($path, '/inheritance:d') -Lenient
        }
        # A grant made before this list existed left the account's ACE here; after
        # /inheritance:d it is explicit, so it can be taken back out.
        if ($null -ne $account) {
            $present = $false
            foreach ($rule in $acl.Access) {
                try {
                    $sid = $rule.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier])
                } catch {
                    continue
                }
                if ($sid -eq $account.SID) { $present = $true; break }
            }
            if ($present) {
                Invoke-Icacls @($path, '/remove:g', $User, '/C') -Lenient
            }
        }
    }
}

function Grant-Profile {
    $profile = [Environment]::GetFolderPath('UserProfile')
    $grant = if ($Mode -eq 'no-del-home') { '(OI)(CI)(RX,W)' } else { '(OI)(CI)(RX)' }
    $rights = if ($Mode -eq 'no-del-home') { 'ReadAndExecute, Write, Synchronize' } else { 'ReadAndExecute, Synchronize' }
    Grant -Path $profile -Rights $rights -Arguments @($profile, '/grant:r', ('{0}:{1}' -f $User, $grant), '/C')
    Get-ChildItem -LiteralPath $profile -Force -ErrorAction SilentlyContinue |
        Where-Object {
            $_.Name -ne '.ssh' -and
            # A hole is not the account's to enter; granting it here would put the
            # ACE back into the subtree Set-CacheHoles just took it out of.
            -not ($CacheHoles -contains $_.Name) -and
            -not ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -and
            # no-del-home keeps its delete exceptions below; a blanket grant here
            # would replace .cargo's (M) with the mode's (RX,W).
            -not ($Mode -eq 'no-del-home' -and $_.Name -eq '.cargo')
        } |
        ForEach-Object {
            Grant -Path $_.FullName -Rights $rights `
                -Arguments @($_.FullName, '/grant:r', ('{0}:{1}' -f $User, $grant), '/C') -Lenient
        }
    if ($Mode -eq 'no-del-home') {
        # The same three exceptions the default account has: a build/tool cleans
        # its own cache and temp files, which the "never delete" rule would block.
        foreach ($relative in @('.cargo', 'AppData\Local\Temp', 'AppData\Local\mbx')) {
            $path = Join-Path $profile $relative
            if (Test-Path -LiteralPath $path) {
                Grant -Path $path -Rights 'Modify' `
                    -Arguments @($path, '/grant:r', ('{0}:(OI)(CI)(M)' -f $User), '/C') -Lenient
            }
        }
    }
}

function Grant-SshDirectory {
    $ssh = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.ssh'
    if (Test-Path -LiteralPath $ssh) {
        Grant -Path $ssh -Rights 'Read, Synchronize' -Arguments @($ssh, '/grant:r', ('{0}:(OI)(CI)(R)' -f $User), '/C')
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
function Set-MarkedFile {
    param(
        [string] $Path,
        [string] $Begin,
        [string] $End,
        [string[]] $Lines
    )
    $existing = @()
    if (Test-Path -LiteralPath $Path) {
        $existing = @(Get-Content -LiteralPath $Path)
    }
    $out = New-Object System.Collections.Generic.List[string]
    $inside = $false
    $found = $false
    foreach ($line in $existing) {
        if ($line.Trim() -eq $Begin) { $inside = $true; $found = $true; continue }
        if ($inside) {
            if ($line.Trim() -eq $End) { $inside = $false }
            continue
        }
        $out.Add($line)
    }
    if ($Lines.Count -eq 0) {
        if (-not $found) { return }
    } else {
        if ($out.Count -gt 0 -and $out[$out.Count - 1].Trim() -ne '') { $out.Add('') }
        $out.Add($Begin)
        foreach ($line in $Lines) { $out.Add($line) }
        $out.Add($End)
    }
    $text = ($out -join "`r`n").TrimEnd()
    if ($text.Length -eq 0) {
        Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    } else {
        $parent = Split-Path -Parent $Path
        if (-not (Test-Path -LiteralPath $parent)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
        [System.IO.File]::WriteAllText($Path, ($text + "`r`n"),
            (New-Object System.Text.UTF8Encoding($false)))
    }
}

function Set-SshConfig {
    $begin = '# gongga exec-setup: {0}' -f $User
    $end = '# end gongga exec-setup: {0}' -f $User
    Set-MarkedFile -Path $SystemConfig -Begin $begin -End $end -Lines @(
        ('Match User {0}' -f $User),
        ('    IdentityFile {0}' -f ($SshKey -replace '\\', '/')),
        '    IdentitiesOnly yes'
    )
}

function Remove-SshConfig {
    $begin = '# gongga exec-setup: {0}' -f $User
    $end = '# end gongga exec-setup: {0}' -f $User
    Set-MarkedFile -Path $SystemConfig -Begin $begin -End $end -Lines @()
}

function Get-AgentHome {
    $account = Get-LocalUser -Name $User -ErrorAction SilentlyContinue
    if ($null -ne $account) {
        $profileKey = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\{0}' -f $account.SID.Value
        $profile = Get-ItemProperty -LiteralPath $profileKey -Name ProfileImagePath -ErrorAction SilentlyContinue
        if ($null -ne $profile) {
            return [Environment]::ExpandEnvironmentVariables($profile.ProfileImagePath)
        }
    }
    $serverHome = [Environment]::GetFolderPath('UserProfile')
    return Join-Path (Split-Path -Parent $serverHome) $User
}

function Set-SshAcl {
    param([string] $Path, [string] $Rights)
    $item = Get-Item -LiteralPath $Path -Force
    $administratorRights = if ($item.PSIsContainer) { '(OI)(CI)(F)' } else { '(F)' }
    # Grant before /setowner: a new file can inherit only the account's ACE from
    # its protected directory, so changing the owner first can remove the last
    # ACE that lets this process write the DACL.
    Invoke-Icacls @($Path, '/grant:r', ('{0}:{1}' -f $User, $Rights),
        ('*S-1-5-18:{0}' -f $administratorRights),
        ('*S-1-5-32-544:{0}' -f $administratorRights))
    Invoke-Icacls @($Path, '/setowner', $User, '/C')
    Invoke-Icacls @($Path, '/inheritance:r')
}

function Update-SshFallback {
    param([switch] $Remove)
    if (-not (Test-Path -LiteralPath $SshConfig)) { return }
    $begin = '# gongga exec-setup fallback: {0}' -f $User
    $end = '# end gongga exec-setup fallback: {0}' -f $User
    $lines = @()
    if (-not $Remove) {
        $lines = @(
            'Match all',
            ('    IdentityFile {0}' -f ($SshKey -replace '\\', '/')),
            '    IdentitiesOnly yes'
        )
    }
    Set-MarkedFile -Path $SshConfig -Begin $begin -End $end -Lines $lines
}

function Set-AgentSshState {
    $agentSsh = Join-Path (Get-AgentHome) '.ssh'
    if (-not (Test-Path -LiteralPath $agentSsh)) {
        New-Item -ItemType Directory -Path $agentSsh -Force | Out-Null
    }
    Set-SshAcl -Path $agentSsh -Rights '(OI)(CI)(F)'

    $begin = '# gongga exec-setup: {0}' -f $User
    $end = '# end gongga exec-setup: {0}' -f $User
    $agentConfig = Join-Path $agentSsh 'config'
    $configLines = @()
    if (Test-Path -LiteralPath $SshConfig) {
        $copy = $SshKey -replace '\\', '/'
        $source = $SshSource -replace '\\', '/'
        $insideFallback = $false
        foreach ($line in (Get-Content -LiteralPath $SshConfig)) {
            if ($line -match '^# gongga exec-setup fallback: ') {
                $insideFallback = $true
                continue
            }
            if ($insideFallback) {
                if ($line -match '^# end gongga exec-setup fallback: ') {
                    $insideFallback = $false
                }
                continue
            }
            $line = $line -replace ('(?i)' + [regex]::Escape($source) + '(?![A-Za-z0-9_.-])'), $copy
            $line = $line -replace '(?i)~[/\\]\.ssh/id_ed25519(?![A-Za-z0-9_.-])', $copy
            $configLines += $line
        }
        # A copied Host or Match block must not capture settings appended later.
        $configLines += 'Match all'
    }
    Set-MarkedFile -Path $agentConfig -Begin $begin -End $end -Lines $configLines
    if (Test-Path -LiteralPath $agentConfig) {
        Set-SshAcl -Path $agentConfig -Rights '(F)'
    }

    $agentKnownHosts = Join-Path $agentSsh 'known_hosts'
    $knownHostLines = @()
    if (Test-Path -LiteralPath $SshKnownHosts) {
        $knownHostLines = @(Get-Content -LiteralPath $SshKnownHosts)
    }
    Set-MarkedFile -Path $agentKnownHosts -Begin $begin -End $end -Lines $knownHostLines
    if (Test-Path -LiteralPath $agentKnownHosts) {
        Set-SshAcl -Path $agentKnownHosts -Rights '(F)'
    }
    # Git for Windows' MSYS OpenSSH reads the server profile's config even when
    # HOME names the account. The source identity stays first; this marked
    # fallback lets the account authenticate after that unreadable file is tried.
    Update-SshFallback
}

function Remove-AgentSshState {
    $agentSsh = Join-Path (Get-AgentHome) '.ssh'
    $begin = '# gongga exec-setup: {0}' -f $User
    $end = '# end gongga exec-setup: {0}' -f $User
    Set-MarkedFile -Path (Join-Path $agentSsh 'config') -Begin $begin -End $end -Lines @()
    Set-MarkedFile -Path (Join-Path $agentSsh 'known_hosts') -Begin $begin -End $end -Lines @()
    if ((Test-Path -LiteralPath $agentSsh) -and
        @(Get-ChildItem -LiteralPath $agentSsh -Force).Count -eq 0) {
        Remove-Item -LiteralPath $agentSsh -Force
    }
    Update-SshFallback -Remove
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
    Set-SshAcl -Path $SshKey -Rights '(R)'
    Set-SshConfig
    Set-AgentSshState
}

function Remove-SshKey {
    Remove-SshCopyFile
    Remove-SshConfig
    Remove-AgentSshState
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
            $actions += ('copy {0} and {1} into {2}' -f $SshConfig, $SshKnownHosts, (Join-Path (Get-AgentHome) '.ssh'))
            $actions += ('add an IdentityFile fallback for {0} to {1}' -f $User, $SshConfig)
            $actions += ('add Match User {0} to {1}' -f $User, $SystemConfig)
        } else {
            $actions += ('ssh = "copy": no key at {0}; skipped' -f $SshSource)
        }
    }
    return $actions
}

if ($Windowless) {
    Hide-OwnConsole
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
        '-WindowStyle', 'Hidden',
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Quote-Argument $PSCommandPath),
        '-Mode', (Quote-Argument $Mode), '-User', (Quote-Argument $User),
        '-PasswordFile', (Quote-Argument $PasswordFile),
        '-GonggaHome', (Quote-Argument $GonggaHome), '-Ssh', (Quote-Argument $Ssh),
        '-Windowless'
    )
    if ($Remove) {
        $arguments += '-Remove'
    }
    try {
        # One string of already-quoted words: ShellExecuteEx takes parameters as a
        # command line, not as an argument list.
        $code = Invoke-Elevated -Arguments ($arguments -join ' ')
        if ($code -eq 0) { exit 0 }
        exit 1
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

    Set-CacheHoles
    Grant-Profile
    if (Test-Path -LiteralPath $GonggaHome) {
        Grant -Path $GonggaHome -Rights 'ReadAndExecute, Synchronize' `
            -Arguments @($GonggaHome, '/grant:r', ('{0}:(OI)(CI)(RX)' -f $User), '/C')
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

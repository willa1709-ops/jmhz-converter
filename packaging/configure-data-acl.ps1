param(
    [Parameter(Mandatory=$true)][string]$DataRoot,
    [switch]$VerifyOnly
)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'This command requires Windows and NTFS.' }
# Use the ACL provider from this host. A PowerShell 7 parent can pass a module
# search path that otherwise makes Windows PowerShell load an incompatible DLL.
$aclModule = Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Security/Microsoft.PowerShell.Security.psd1'
Import-Module -Name $aclModule -ErrorAction Stop
$full = [IO.Path]::GetFullPath($DataRoot).TrimEnd('\')
$driveRoot = [IO.Path]::GetPathRoot($full + '\')
if ($full.StartsWith('\\') -or $full -eq $driveRoot.TrimEnd('\')) {
    throw 'Use a dedicated local data folder, never a drive root or UNC path.'
}
$drive = New-Object IO.DriveInfo($driveRoot)
if ($drive.DriveType -ne [IO.DriveType]::Fixed -or $drive.DriveFormat -ne 'NTFS') {
    throw 'Use a dedicated folder on a fixed local NTFS volume.'
}

function Assert-NoReparsePoint([IO.FileAttributes]$Attributes) {
    if (($Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw 'Links and junctions are not allowed in the data path or tree.'
    }
}

# Check existing ancestors, including a junction that redirects a new data root.
$ancestors = New-Object System.Collections.Stack
for ($item = New-Object IO.DirectoryInfo($full); $null -ne $item; $item = $item.Parent) {
    $ancestors.Push($item.FullName)
}
while ($ancestors.Count -gt 0) {
    $ancestor = Get-Item -LiteralPath ([string]$ancestors.Pop()) -Force -ErrorAction SilentlyContinue
    if ($null -ne $ancestor) { Assert-NoReparsePoint $ancestor.Attributes }
}

if (-not $VerifyOnly) { [IO.Directory]::CreateDirectory($full) | Out-Null }
$pending = New-Object System.Collections.Stack
$pending.Push($full)
$entries = New-Object 'System.Collections.Generic.List[object]'
while ($pending.Count -gt 0) {
    $path = [string]$pending.Pop()
    $attributes = [IO.File]::GetAttributes($path)
    Assert-NoReparsePoint $attributes
    $directory = ($attributes -band [IO.FileAttributes]::Directory) -ne 0
    if ($path -eq $full -and -not $directory) { throw 'The data root must be a directory.' }
    $entries.Add([PSCustomObject]@{ Path=$path; Directory=$directory })
    if ($directory) {
        foreach ($child in [IO.Directory]::GetFileSystemEntries($path)) { $pending.Push($child) }
    }
}

$account = [Security.Principal.WindowsIdentity]::GetCurrent().User
$system = New-Object Security.Principal.SecurityIdentifier('S-1-5-18')
if ($account.Value -eq $system.Value) { throw 'Run this command as the intended application user.' }
$principals = @($account, $system)
$allowed = @($account.Value, $system.Value)
# Windows can assign the privileged Administrators group as owner to files
# created by an elevated process. It receives no access rule from this script.
$administrators = 'S-1-5-32-544'
$ownerRights = 'S-1-3-4'
$allowedOwners = $allowed + $administrators
# CPython mkdir(0700) sets an exact protected ACL of SYSTEM, Administrators,
# and OWNER RIGHTS. A regular child may also inherit that ACL.
$pythonAcl = @($system.Value, $administrators, $ownerRights)
$sidType = [Security.Principal.SecurityIdentifier]
$all = [Security.AccessControl.FileSystemRights]::FullControl
$inheritAll = [Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit'
$none = [Security.AccessControl.PropagationFlags]::None
$allow = [Security.AccessControl.AccessControlType]::Allow

if (-not $VerifyOnly) {
    try {
        foreach ($entry in $entries) {
            $stage = 'read ACL'
            $acl = Microsoft.PowerShell.Security\Get-Acl -LiteralPath $entry.Path
            if ($entry.Directory) {
                $inherit = $inheritAll
            } else {
                $inherit = [Security.AccessControl.InheritanceFlags]::None
            }
            $stage = 'prepare ACL'
            if ($acl.GetOwner($sidType).Value -notin $allowedOwners) {
                $acl.SetOwner($account)
            }
            $acl.SetAccessRuleProtection($true, $false)
            foreach ($rule in @($acl.GetAccessRules($true, $false, $sidType))) {
                $acl.PurgeAccessRules($rule.IdentityReference)
            }
            foreach ($principal in $principals) {
                $rule = [Security.AccessControl.FileSystemAccessRule]::new($principal, $all, $inherit, $none, $allow)
                $acl.AddAccessRule($rule)
            }
            $stage = 'write ACL'
            Microsoft.PowerShell.Security\Set-Acl -LiteralPath $entry.Path -AclObject $acl
        }
    } catch {
        throw ("ACL update failed at '{0}' ({1}). Keep the application closed and verify the data tree." -f $stage, $_.FullyQualifiedErrorId)
    }
}

foreach ($entry in $entries) {
    $acl = Microsoft.PowerShell.Security\Get-Acl -LiteralPath $entry.Path
    $owner = $acl.GetOwner($sidType).Value
    if ($owner -notin $allowedOwners) { throw 'The data ACL has an unexpected owner.' }
    if ($entry.Path -eq $full -and -not $acl.AreAccessRulesProtected) { throw 'The data root still inherits access.' }
    $rules = @($acl.GetAccessRules($true, $true, $sidType))
    $expected = $allowed
    if ($entry.Path -ne $full -and $rules.IdentityReference.Value -contains $ownerRights) {
        $expected = $pythonAcl
    }
    foreach ($rule in $rules) {
        if ($rule.IdentityReference.Value -notin $expected -or $rule.AccessControlType -ne 'Allow') {
            throw 'The data ACL grants access outside the approved application or CPython permissions.'
        }
    }
    foreach ($sid in $expected) {
        $fullRules = @($rules | Where-Object {
            $_.IdentityReference.Value -eq $sid -and
            $_.FileSystemRights -eq $all -and $_.PropagationFlags -eq 'None' -and
            (-not $entry.Directory -or $_.InheritanceFlags -eq $inheritAll)
        })
        if ($fullRules.Count -eq 0) { throw 'The data ACL is missing required access or inheritance.' }
    }
}
Write-Output ("Private NTFS ACL verified for {0} entries." -f $entries.Count)

# Install the skills on Windows: each skill for Claude Code and/or OpenCode, and its `<app>-lite`
# command for PowerShell/cmd (<skill>.cmd) and Git Bash (<skill>, a sh script), both in
# %USERPROFILE%\.local\bin. The apps themselves come from the ArtCraft launcher or each release's
# Windows installer (C:\Program Files\<App>); this only says which are found. Safe to run again.
#
# Usage: powershell -ExecutionPolicy Bypass -File .\install.ps1 [-Claude] [-OpenCode] [-Force] [-NoPath] [SKILL...]
#   SKILL      photocraft-lite, pdfcraft-lite, ... (default: all; see $AllSkills)
#   no -Claude/-OpenCode: both
#   -Force     replace a skill folder or command of the same name that this script didn't make
#   -NoPath    don't add %USERPROFILE%\.local\bin to your user PATH
param(
    [switch]$Claude,
    [switch]$OpenCode,
    [switch]$Force,
    [switch]$NoPath,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Skills
)
$ErrorActionPreference = 'Stop'

$Repo = $PSScriptRoot
$Mark = 'made by artcraft-skills-lite install.ps1'
# skill = tool script (the same list as install.sh's all_skills)
$AllSkills = [ordered]@{
    'photocraft-lite' = 'pc.py'; 'filmcraft-lite' = 'fc.py'; 'lightcraft-lite' = 'lc.py'
    'effectcraft-lite' = 'ec.py'; 'anicraft-lite' = 'ac.py'; 'soundcraft-lite' = 'sc.py'
    'texturecraft-lite' = 'tc.py'; 'materialcraft-lite' = 'mc.py'; 'vectorcraft-lite' = 'vc.py'
    'designcraft-lite' = 'dc.py'; 'figcraft-lite' = 'gc.py'; 'pdfcraft-lite' = 'pf.py'
    'wordcraft-lite' = 'wc.py'; 'deckcraft-lite' = 'kc.py'; 'gridcraft-lite' = 'gr.py'
    'cadcraft-lite' = 'cd.py'; 'craft-anything-lite' = 'ca.py'
}

foreach ($s in $Skills) {
    if ($s.StartsWith('-')) { Write-Error "unknown option: $s (see the top of install.ps1)"; exit 2 }
    if (-not $AllSkills.Contains($s)) { Write-Error "unknown skill: $s (see the top of install.ps1)"; exit 2 }
}
$Wanted = if ($Skills) { $Skills } else { @($AllSkills.Keys) }
if (-not $Claude -and -not $OpenCode) { $Claude = $true; $OpenCode = $true }

$UserHome = $env:USERPROFILE
$Bin = Join-Path $UserHome '.local\bin'

function Write-NoBom([string]$Path, [string]$Text) {
    [System.IO.File]::WriteAllText($Path, $Text, (New-Object System.Text.UTF8Encoding($false)))
}

# Python 3.11+: the py launcher first, then python/python3 on PATH; only a real .exe, never the
# Microsoft Store stub (it only opens the Store) or a .bat/.cmd shim (pyenv-win's run cmd.exe and
# cscript, each in a window of its own when no console is around: 2026-12-10)
$Python = $null
foreach ($name in 'py', 'python', 'python3') {
    foreach ($c in @(Get-Command $name -CommandType Application -ErrorAction SilentlyContinue)) {
        if ($c.Source -like '*\WindowsApps\*' -or [IO.Path]::GetExtension($c.Source) -ne '.exe') { continue }
        $pyArgs = if ($name -eq 'py') { @('-3', '-c') } else { @('-c') }
        # no quotes in the code: Windows PowerShell 5.1 drops embedded double quotes on a native call
        try {
            $exe = & $c.Source @pyArgs 'import sys; print(sys.executable if sys.version_info >= (3, 11) else 0)' 2>$null
        } catch { $exe = $null }
        if ($exe -and "$exe".Trim() -ne '0') { $Python = "$exe".Trim(); break }
    }
    if ($Python) { break }
}
if (-not $Python) { Write-Error 'Python 3.11 or newer is needed (python.org; not the Microsoft Store stub)'; exit 1 }

function Test-Ours([string]$Dest, [string]$Skill) {
    $item = Get-Item -LiteralPath $Dest -Force -ErrorAction SilentlyContinue
    if (-not $item) { return $false }
    if ($item.LinkType -eq 'Junction') {
        $t = @($item.Target)[0]
        return $t -and ([IO.Path]::GetFullPath($t).TrimEnd('\') -eq [IO.Path]::GetFullPath($Skill).TrimEnd('\'))
    }
    return Test-Path -LiteralPath (Join-Path $Dest '.installed-by-artcraft-skills-lite')
}

function Remove-Placed([string]$Dest) {
    $item = Get-Item -LiteralPath $Dest -Force
    if ($item.LinkType -eq 'Junction' -or $item.LinkType -eq 'SymbolicLink') {
        # the link only, never what it points to (Remove-Item -Recurse on a junction can empty its target)
        [System.IO.Directory]::Delete($Dest)
    } elseif ($item.PSIsContainer) {
        Remove-Item -LiteralPath $Dest -Recurse -Force
    } else {
        Remove-Item -LiteralPath $Dest -Force
    }
}

function Install-Skill([string]$Skill, [string]$Dest, [string]$Mode) {  # Mode: link (a junction) | copy
    if (Test-Path -LiteralPath $Dest) {
        if (-not (Test-Ours $Dest $Skill) -and -not $Force) {
            Write-Host "skip ${Dest}: something else is there (use -Force to replace it)"
            return
        }
        Remove-Placed $Dest
    }
    New-Item -ItemType Directory -Force -Path (Split-Path $Dest) | Out-Null
    if ($Mode -eq 'link') {
        # a junction needs no admin rights (a symlink does) and follows the clone, as install.sh's link
        New-Item -ItemType Junction -Path $Dest -Target $Skill | Out-Null
    } else {
        Copy-Item -LiteralPath $Skill -Destination $Dest -Recurse
        Get-ChildItem -LiteralPath $Dest -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
        Write-NoBom (Join-Path $Dest '.installed-by-artcraft-skills-lite') "copied from $Skill`n"
    }
    Write-Host "skill: $Dest"
}

function Install-Command([string]$Name, [string]$Script) {
    $cmd, $sh = (Join-Path $Bin "$Name.cmd"), (Join-Path $Bin $Name)
    foreach ($f in $cmd, $sh) {
        if ((Test-Path -LiteralPath $f) -and -not $Force -and
            -not (Select-String -LiteralPath $f -SimpleMatch $Mark -Quiet -ErrorAction SilentlyContinue)) {
            Write-Host "skip ${f}: something else is there (use -Force to replace it)"
            return
        }
    }
    foreach ($f in $cmd, $sh) { if (Test-Path -LiteralPath $f) { Remove-Placed $f } }
    # -X utf8: plans, file names and the apps' output are UTF-8 (Windows' default code page isn't)
    Write-NoBom $cmd "@echo off`r`nrem $Mark`r`n`"$Python`" -X utf8 `"$Script`" %*`r`n"
    $fwd = { param($p) $p -replace '\\', '/' }
    Write-NoBom $sh "#!/bin/sh`n# $Mark`nexec `"$(& $fwd $Python)`" -X utf8 `"$(& $fwd $Script)`" `"`$@`"`n"
    Write-Host "command: $cmd (and $Name for Git Bash)"
}

New-Item -ItemType Directory -Force -Path $Bin | Out-Null
foreach ($name in $Wanted) {
    $skill = Join-Path $Repo $name
    $script = Join-Path $skill "scripts\$($AllSkills[$name])"
    $app = $name -replace '-lite$', ''
    $found = & $Python -X utf8 (Join-Path $Repo 'shared\lite.py') find $app 2>&1 | Out-String
    if ($LASTEXITCODE -eq 0) {
        Write-Host "$app is installed ($($found.Trim()))"
    } else {
        Write-Host "note: $app isn't installed yet: get it from the ArtCraft launcher or https://github.com/storytold/$app/releases"
    }
    Install-Command $name $script
    if ($Claude) { Install-Skill $skill (Join-Path $UserHome ".claude\skills\$name") 'link' }
    if ($OpenCode) { Install-Skill $skill (Join-Path $UserHome ".config\opencode\skills\$name") 'copy' }
}

if (-not $NoPath) {
    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $parts = @(($userPath -split ';') | Where-Object { $_ } | ForEach-Object { $_.TrimEnd('\') })
    if ($parts -notcontains $Bin.TrimEnd('\')) {
        [Environment]::SetEnvironmentVariable('Path', (@($parts) + $Bin) -join ';', 'User')
        Write-Host "added $Bin to your user PATH (new terminals see it)"
    }
}
Write-Host 'done. Start a new agent session to pick the skills up.'

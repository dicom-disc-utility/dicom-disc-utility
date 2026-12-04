<#
  DICOM Disc Utility - installer for Windows 10/11.
  Downloads the latest program and the free Weasis disc viewer, and adds Start menu and desktop
  shortcuts. Everything goes in your own user folder: no administrator rights are needed.

  Run it again at any time to update. To remove everything:  install.ps1 -Uninstall
  Options:  -NoViewer        skip the disc viewer (about 55 MB download)
            -NoDesktopIcon   no desktop shortcut
#>
param([switch]$Uninstall, [switch]$NoViewer, [switch]$NoDesktopIcon)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'          # makes downloads much faster in Windows PowerShell
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Name      = 'DICOM Disc Utility'
$Repo      = 'dicom-disc-utility/dicom-disc-utility'
$ViewerRepo = 'nroduit/Weasis'
$Dest      = Join-Path $env:LOCALAPPDATA "Programs\$Name"
$Exe       = Join-Path $Dest "$Name.exe"
$StartLnk  = Join-Path ([Environment]::GetFolderPath('Programs')) "$Name.lnk"
$DeskLnk   = Join-Path ([Environment]::GetFolderPath('Desktop')) "$Name.lnk"
$Work      = Join-Path $env:TEMP "ddu-install-$PID"

function Say($text)  { Write-Host "  $text" }
function Step($text) { Write-Host ""; Write-Host "> $text" -ForegroundColor Cyan }
function Fail($text) { throw $text }
function Cleanup     { if (Test-Path $Work) { Remove-Item $Work -Recurse -Force -ErrorAction SilentlyContinue } }
function Pause-IfDoubleClicked { if ($env:DDU_PAUSE) { Write-Host ""; Read-Host "Press Enter to close" | Out-Null } }

function Latest-Asset($repo, $pattern) {
    $rel = Invoke-RestMethod "https://api.github.com/repos/$repo/releases/latest" -Headers @{ 'User-Agent' = 'ddu-installer' }
    $a = $rel.assets | Where-Object { $_.name -match $pattern } | Select-Object -First 1
    if (-not $a) { throw "no file matching '$pattern' in the latest $repo release" }
    [pscustomobject]@{ Version = $rel.tag_name; Url = $a.browser_download_url; Name = $a.name; Size = $a.size }
}

function Download($url, $file) {
    Invoke-WebRequest $url -OutFile $file -UseBasicParsing -Headers @{ 'User-Agent' = 'ddu-installer' }
}

function Shortcut($lnk, $target, $workdir) {
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
    $s.TargetPath = $target; $s.WorkingDirectory = $workdir; $s.IconLocation = "$target,0"; $s.Save()
}

# Everything runs inside Main so that a problem never closes the PowerShell window it was pasted into.
function Main {
    Write-Host ""
    Write-Host "  $Name" -ForegroundColor White

    # ------------------------------------------------------------------ uninstall
    if ($Uninstall) {
        Step "Removing $Name"
        Get-Process | Where-Object { $_.Path -and $_.Path -like "$Dest\*" } | Stop-Process -Force -ErrorAction SilentlyContinue
        foreach ($p in $StartLnk, $DeskLnk) { if (Test-Path $p) { Remove-Item $p -Force } }
        if (Test-Path $Dest) { Remove-Item $Dest -Recurse -Force }
        Say "Removed the program, the viewer and the shortcuts."
        Say "Your settings and logs are kept in $env:LOCALAPPDATA\$Name - delete that folder too if you want them gone."
        return
    }

    if ([Environment]::OSVersion.Platform -ne 'Win32NT' -or -not [Environment]::Is64BitOperatingSystem) {
        Fail "this needs 64-bit Windows 10 or 11."
    }
    New-Item -ItemType Directory -Force -Path $Dest, $Work | Out-Null

    # ------------------------------------------------------------------ the program
    Step "Getting the program"
    try { $app = Latest-Asset $Repo '\.exe$' } catch { Fail "could not reach GitHub to find the latest version ($($_.Exception.Message)). Check the internet connection and try again." }
    Say "Version $($app.Version), $([math]::Round($app.Size / 1MB)) MB"
    $newExe = Join-Path $Work 'app.exe'
    try { Download $app.Url $newExe } catch { Fail "the download did not finish ($($_.Exception.Message))." }
    if ((Get-Item $newExe).Length -ne $app.Size) { Fail "the download is incomplete. Try again." }
    $running = @(Get-Process | Where-Object { $_.Path -eq $Exe })
    if ($running) {
        Say "Closing the running copy so it can be updated"
        $running | ForEach-Object { $_.CloseMainWindow() | Out-Null }; Start-Sleep 3
        $running | Where-Object { -not $_.HasExited } | Stop-Process -Force -ErrorAction SilentlyContinue
    }
    Copy-Item $newExe $Exe -Force
    Unblock-File $Exe -ErrorAction SilentlyContinue
    Set-Content (Join-Path $Dest 'version.txt') $app.Version
    Say "Installed in $Dest"

    # ------------------------------------------------------------------ the disc viewer
    if (-not $NoViewer) {
        Step "Getting the disc viewer (Weasis, free and open source)"
        $viewer = Join-Path $Dest 'viewer'
        $have = Join-Path $viewer 'weasis-version.txt'
        try { $w = Latest-Asset $ViewerRepo 'x86-64\.msi$' } catch { $w = $null; Say "Could not check for the viewer ($($_.Exception.Message)). The program works without it; run this again later to add it." }
        if ($w -and (Test-Path $have) -and ((Get-Content $have) -eq $w.Version) -and (Test-Path (Join-Path $viewer 'Weasis.exe'))) {
            Say "Already up to date ($($w.Version))"
        } elseif ($w) {
            Say "Version $($w.Version), $([math]::Round($w.Size / 1MB)) MB - this can take a few minutes"
            $msi = Join-Path $Work $w.Name
            try { Download $w.Url $msi } catch { Fail "the viewer download did not finish ($($_.Exception.Message))." }
            $sig = Get-AuthenticodeSignature $msi
            if ($sig.Status -ne 'Valid') { Fail "the viewer download is not correctly signed ($($sig.Status)). Nothing was changed." }
            Say "Unpacking (nothing is installed in Windows)"
            $unpack = Join-Path $Work 'unpacked'
            $p = Start-Process msiexec.exe -ArgumentList @('/a', "`"$msi`"", '/qn', "TARGETDIR=`"$unpack`"") -Wait -PassThru
            $found = Get-ChildItem $unpack -Recurse -Filter 'Weasis.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($p.ExitCode -ne 0 -or -not $found) { Fail "the viewer could not be unpacked (Windows Installer code $($p.ExitCode)). The program is installed and works without it." }
            if (Test-Path $viewer) { Remove-Item $viewer -Recurse -Force }
            Move-Item $found.Directory.FullName $viewer
            Set-Content $have $w.Version
            Say "Ready. To put it on every disc, tick 'Put the image viewer on every disc' in Connection settings."
        }
    }

    # ------------------------------------------------------------------ shortcuts
    Step "Adding shortcuts"
    Shortcut $StartLnk $Exe $Dest
    Say "Start menu: $Name"
    if (-not $NoDesktopIcon) { Shortcut $DeskLnk $Exe $Dest; Say "Desktop: $Name" }

    Write-Host ""
    Write-Host "  Done. Start '$Name' from the Start menu or the desktop." -ForegroundColor Green
    Say "Windows may ask once before the first start, because the program is not code-signed yet:"
    Say "click 'More info' and then 'Run anyway'."
}

try { Main }
catch {
    Write-Host ""
    Write-Host "  PROBLEM: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "  Nothing you already had was removed. Run the installer again once the problem is sorted."
}
finally { Cleanup; Pause-IfDoubleClicked }

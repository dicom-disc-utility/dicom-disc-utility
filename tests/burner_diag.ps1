# Read-only diagnostics for the disc burner. Changes nothing, writes nothing to the disc.
"==== burner diagnostics $(Get-Date -Format 'dd/MM/yyyy HH:mm:ss')"
"-- who"
"user: $env:USERNAME   computer: $env:COMPUTERNAME"
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
"running elevated (admin): $admin"
"-- drives Windows lists"
Get-CimInstance Win32_CDROMDrive | ForEach-Object { "{0} | {1} | media loaded: {2} | status: {3}" -f $_.Drive, $_.Name, $_.MediaLoaded, $_.Status }
"-- policy: removable storage rules (blank = none set)"
foreach ($root in 'HKLM:', 'HKCU:') {
  $k = "$root\SOFTWARE\Policies\Microsoft\Windows\RemovableStorageDevices"
  if (Test-Path $k) {
    Get-ChildItem $k -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
      $p = Get-ItemProperty $_.PSPath
      $vals = ($p.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } | ForEach-Object { "$($_.Name)=$($_.Value)" }) -join ', '
      "$($_.Name) : $vals" }
    $p = Get-ItemProperty $k -ErrorAction SilentlyContinue
    ($p.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } | ForEach-Object { "$k : $($_.Name)=$($_.Value)" })
  } else { "$k : not present" }
}
"-- policy: Explorer CD burning (NoCDBurning=1 means switched off)"
foreach ($k in 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Policies\Explorer', 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\Explorer') {
  $v = (Get-ItemProperty $k -ErrorAction SilentlyContinue).NoCDBurning
  "$k : NoCDBurning=$v"
}
"-- Windows burning service (IMAPI2), tried directly, not through the program"
try {
  $m = New-Object -ComObject IMAPI2.MsftDiscMaster2
  "recorders found: $($m.Count)   burning supported here: $($m.IsSupportedEnvironment)"
  for ($i = 0; $i -lt $m.Count; $i++) {
    $id = $m.Item($i)
    try {
      $r = New-Object -ComObject IMAPI2.MsftDiscRecorder2
      $r.InitializeDiscRecorder($id)
      "[$i] OPENED: $($r.VendorId.Trim()) $($r.ProductId.Trim())  letters: $($r.VolumePathNames -join ' ')"
      try {
        $f = New-Object -ComObject IMAPI2.MsftDiscFormat2Data
        $f.Recorder = $r; $f.ClientName = 'DiscUtilityCheck'
        "    disc supported: $($f.IsCurrentMediaSupported($r))  blank: $($f.MediaHeuristicallyBlank)  free MB: $([math]::Round($f.FreeSectorsOnMedia * 2048 / 1MB))"
      } catch { "    disc check failed: $($_.Exception.Message)" }
    } catch { "[$i] COULD NOT OPEN: $($_.Exception.Message)  (HRESULT 0x{0:X8})" -f $_.Exception.HResult }
  }
} catch { "IMAPI2 not available: $($_.Exception.Message)" }
"-- end"

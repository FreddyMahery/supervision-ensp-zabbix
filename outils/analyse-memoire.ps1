# analyse-memoire.ps1 : qui consomme la RAM, et le fichier d'echange est-il suffisant ?
# Lecture seule. Lancer en administrateur, idealement avec eNSP et la VM demarres.
#   Set-ExecutionPolicy -Scope Process Bypass
#   & "D:\datacomHCIA\Software\supervision-ensp-zabbix\outils\analyse-memoire.ps1"
$rapport = Join-Path $PSScriptRoot "analyse-memoire.txt"
$s = New-Object System.Collections.Generic.List[string]
function T($t) { $script:s.Add(""); $script:s.Add("===== $t =====") }
function A($o) { $script:s.Add(($o | Out-String -Width 200).TrimEnd()) }
$s.Add("Analyse du $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')")

$os = Get-CimInstance Win32_OperatingSystem
T "Memoire physique et memoire engagee (commit)"
A ([pscustomobject]@{
  RAM_totale_Go       = [math]::Round($os.TotalVisibleMemorySize/1MB,1)
  RAM_libre_Go        = [math]::Round($os.FreePhysicalMemory/1MB,1)
  Commit_limite_Go    = [math]::Round($os.TotalVirtualMemorySize/1MB,1)
  Commit_libre_Go     = [math]::Round($os.FreeVirtualMemory/1MB,1)
})

T "Fichier d'echange (pagefile)"
A (Get-CimInstance Win32_ComputerSystem | Select-Object AutomaticManagedPagefile)
A (Get-CimInstance Win32_PageFileUsage | Select-Object Name, AllocatedBaseSize, CurrentUsage, PeakUsage)
A (Get-CimInstance Win32_PageFileSetting | Select-Object Name, InitialSize, MaximumSize)

T "25 processus qui utilisent le plus de RAM (Mo)"
A (Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 25 Name, Id,
   @{n='RAM_Mo';e={[math]::Round($_.WorkingSet64/1MB)}},
   @{n='Prive_Mo';e={[math]::Round($_.PrivateMemorySize64/1MB)}})

T "RAM totale par application (Mo)"
A (Get-Process | Group-Object Name | ForEach-Object {
     [pscustomobject]@{ Nom=$_.Name; Nb=$_.Count; RAM_Mo=[math]::Round((($_.Group | Measure-Object WorkingSet64 -Sum).Sum)/1MB) } } |
   Sort-Object RAM_Mo -Descending | Select-Object -First 20)

T "eNSP et VirtualBox"
A (Get-Process | Where-Object { $_.Name -match 'eNSP|VBox|Virtual|AR_|vboxheadless' } |
   Select-Object Name, Id, @{n='RAM_Mo';e={[math]::Round($_.WorkingSet64/1MB)}}, Path)

T "Programmes lances au demarrage de Windows"
A (Get-CimInstance Win32_StartupCommand | Select-Object Name, Location)

T "Disques (Go libres)"
A (Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Used -ne $null } | Select-Object Name, @{n='Libre_Go';e={[math]::Round($_.Free/1GB,1)}})

$s | Out-File $rapport -Encoding utf8
Write-Host "Rapport ecrit : $rapport" -ForegroundColor Green

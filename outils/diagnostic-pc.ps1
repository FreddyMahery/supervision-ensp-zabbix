# diagnostic-pc.ps1 : inventaire du PC pour le projet supervision eNSP
# Lecture seule : ce script ne modifie rien.
# A lancer dans PowerShell en ADMINISTRATEUR (pour bcdedit) :
#   Set-ExecutionPolicy -Scope Process Bypass
#   & "D:\datacomHCIA\Software\supervision-ensp-zabbix\outils\diagnostic-pc.ps1"
# Le rapport est ecrit dans diagnostic-pc.txt, a cote du script.

$rapport = Join-Path $PSScriptRoot "diagnostic-pc.txt"
$sortie = New-Object System.Collections.Generic.List[string]
function Titre($t) { $script:sortie.Add(""); $script:sortie.Add("===== $t =====") }
function Ajoute($objet) { $script:sortie.Add(($objet | Out-String).TrimEnd()) }
function Essaie($titre, [scriptblock]$bloc) {
  Titre $titre
  try { Ajoute (& $bloc) } catch { $script:sortie.Add("ERREUR : $($_.Exception.Message)") }
}

$sortie.Add("Diagnostic genere le $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')")
$estAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$sortie.Add("Lance en administrateur : $estAdmin")

Essaie "Systeme" {
  Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber, OSArchitecture
}

Essaie "Memoire vive (Go)" {
  $os = Get-CimInstance Win32_OperatingSystem
  $cs = Get-CimInstance Win32_ComputerSystem
  [pscustomobject]@{
    RAM_totale_Go  = [math]::Round($cs.TotalPhysicalMemory / 1GB, 1)
    RAM_libre_Go   = [math]::Round($os.FreePhysicalMemory * 1KB / 1GB, 1)
  }
}

Essaie "Barrettes de memoire" {
  Get-CimInstance Win32_PhysicalMemory | Select-Object BankLabel, @{n='Go';e={[math]::Round($_.Capacity/1GB,1)}}, Speed
}

Essaie "Processeur et virtualisation" {
  Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors, VirtualizationFirmwareEnabled, VMMonitorModeExtensions
}

Essaie "Hyperviseur Windows (doit etre False / Off)" {
  [pscustomobject]@{ HypervisorPresent = (Get-CimInstance Win32_ComputerSystem).HypervisorPresent }
}

Essaie "bcdedit hypervisorlaunchtype (admin requis)" {
  $l = bcdedit /enum | Select-String hypervisorlaunchtype
  if ($l) { $l } else { "Aucune ligne hypervisorlaunchtype (valeur par defaut, ou bcdedit lance sans droits admin)" }
}

Essaie "Fonctions Windows liees a Hyper-V (admin requis)" {
  Get-WindowsOptionalFeature -Online | Where-Object { $_.FeatureName -match 'Hyper-V|VirtualMachinePlatform|Subsystem-Linux|HypervisorPlatform|Containers' } | Select-Object FeatureName, State
}

Essaie "Integrite de la memoire (HVCI) et VBS" {
  $hvci = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity' -ErrorAction SilentlyContinue
  $dg = Get-CimInstance -Namespace root\Microsoft\Windows\DeviceGuard -ClassName Win32_DeviceGuard -ErrorAction SilentlyContinue
  [pscustomobject]@{
    HVCI_Enabled = if ($hvci) { $hvci.Enabled } else { 'cle absente (desactive)' }
    VBS_Status   = if ($dg) { $dg.VirtualizationBasedSecurityStatus } else { 'inconnu' }
  }
}

Essaie "WSL et Docker" {
  [pscustomobject]@{
    wsl_exe    = [bool](Get-Command wsl.exe -ErrorAction SilentlyContinue)
    Docker     = [bool](Get-Command docker -ErrorAction SilentlyContinue)
    DockerSvc  = (Get-Service com.docker.service -ErrorAction SilentlyContinue).Status
  }
}

Essaie "Disques (Go libres)" {
  Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Used -ne $null } | Select-Object Name, @{n='Libre_Go';e={[math]::Round($_.Free/1GB,1)}}, @{n='Utilise_Go';e={[math]::Round($_.Used/1GB,1)}}
}

$vbox = Join-Path $env:ProgramFiles "Oracle\VirtualBox\VBoxManage.exe"
if (-not (Test-Path $vbox)) { $c = Get-Command VBoxManage -ErrorAction SilentlyContinue; if ($c) { $vbox = $c.Source } }
Essaie "VirtualBox : version" { if (Test-Path $vbox) { & $vbox --version } else { "VBoxManage introuvable" } }
Essaie "VirtualBox : machines virtuelles" { if (Test-Path $vbox) { & $vbox list vms } }
Essaie "VirtualBox : cartes Host-Only" { if (Test-Path $vbox) { & $vbox list hostonlyifs } }
Essaie "VirtualBox : serveurs DHCP" { if (Test-Path $vbox) { & $vbox list dhcpservers } }

Essaie "eNSP : installation" {
  $chemins = @("${env:ProgramFiles}\Huawei\eNSP", "${env:ProgramFiles(x86)}\Huawei\eNSP")
  $trouve = $chemins | Where-Object { Test-Path $_ }
  $reg = Get-ItemProperty 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*','HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -match 'eNSP|VirtualBox|WinPcap|Npcap|Wireshark' } | Select-Object DisplayName, DisplayVersion, InstallLocation
  [pscustomobject]@{ Dossiers_eNSP = ($trouve -join '; ') }
  $reg
}

Essaie "Cartes reseau" {
  Get-NetAdapter | Select-Object Name, InterfaceDescription, Status, MacAddress
}

Essaie "Adresses IPv4" {
  Get-NetIPAddress -AddressFamily IPv4 | Select-Object InterfaceAlias, IPAddress, PrefixLength
}

Essaie "Client SSH Windows" {
  $s = Get-Command ssh -ErrorAction SilentlyContinue
  if ($s) { $s.Source; (& ssh -V) 2>&1 } else { "ssh introuvable" }
}

Essaie "Python sur Windows" {
  $p = Get-Command python -ErrorAction SilentlyContinue
  if ($p) { $p.Source; (& python --version) 2>&1 } else { "python introuvable" }
}

$sortie | Out-File -FilePath $rapport -Encoding utf8
Write-Host "Rapport ecrit : $rapport" -ForegroundColor Green
Get-Content $rapport

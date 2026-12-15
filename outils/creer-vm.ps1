# creer-vm.ps1 : cree la VM Debian "supervision" dans VirtualBox (projet supervision eNSP)
# 2 vCPU, 3 Go RAM, disque 20 Go sur D:, carte 1 NAT, carte 2 Host-Only (192.168.56.0/24)
# Usage (PowerShell) :
#   Set-ExecutionPolicy -Scope Process Bypass
#   & "D:\datacomHCIA\Software\supervision-ensp-zabbix\outils\creer-vm.ps1" -Iso "D:\ISOs\debian-12.15.0-amd64-netinst.iso"
param(
  [Parameter(Mandatory = $true)][string]$Iso,
  [string]$Nom = "supervision",
  [string]$Dossier = "D:\VirtualBox_VMs",
  [int]$RamMo = 3072,
  [int]$Cpus = 2,
  [int]$DisqueMo = 20480,
  [string]$HostOnly = "VirtualBox Host-Only Ethernet Adapter"
)
$ErrorActionPreference = "Stop"
$vbm = Join-Path $env:ProgramFiles "Oracle\VirtualBox\VBoxManage.exe"
if (-not (Test-Path $vbm)) { throw "VBoxManage introuvable : $vbm" }
if (-not (Test-Path $Iso)) { throw "ISO introuvable : $Iso" }
if ((& $vbm list vms) -match "^`"$Nom`" ") { throw "Une VM nommee '$Nom' existe deja : rien n'a ete modifie." }

function V { param([Parameter(ValueFromRemainingArguments = $true)]$a)
  Write-Host "> VBoxManage $($a -join ' ')" -ForegroundColor Cyan
  & $vbm @a
  if ($LASTEXITCODE -ne 0) { throw "Echec : VBoxManage $($a -join ' ')" }
}

$disque = Join-Path $Dossier "$Nom\$Nom.vdi"

V createvm --name $Nom --ostype Debian_64 --basefolder $Dossier --register
V modifyvm $Nom --cpus $Cpus --memory $RamMo --vram 16 --graphicscontroller vmsvga --audio-enabled off --usb off
V modifyvm $Nom --nic1 nat --nic2 hostonly --hostonlyadapter2 $HostOnly
V modifyvm $Nom --boot1 dvd --boot2 disk --boot3 none --boot4 none
V createmedium disk --filename $disque --size $DisqueMo --format VDI
V storagectl $Nom --name SATA --add sata --controller IntelAhci --portcount 2
V storageattach $Nom --storagectl SATA --port 0 --device 0 --type hdd --medium $disque
V storageattach $Nom --storagectl SATA --port 1 --device 0 --type dvddrive --medium $Iso

Write-Host ""
Write-Host "VM '$Nom' creee dans $Dossier." -ForegroundColor Green
& $vbm showvminfo $Nom --machinereadable | Select-String '^(memory|cpus|nic1|nic2|hostonlyadapter2|"SATA-0-0"|"SATA-1-0")='
Write-Host "Demarrage : & `"$vbm`" startvm $Nom   (ou bouton Demarrer dans VirtualBox)"

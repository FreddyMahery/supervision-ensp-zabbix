# nettoyage-windows.ps1 : libere de l'espace disque sans toucher a eNSP, VirtualBox, la VM ni tes documents.
# Supprime : fichiers temporaires (utilisateur et Windows), corbeille, cache de Windows Update,
#            cache d'optimisation de distribution, anciens composants Windows (DISM).
# Lancer en ADMINISTRATEUR, eNSP et la VM fermes :
#   Set-ExecutionPolicy -Scope Process Bypass
#   & "D:\datacomHCIA\Software\supervision-ensp-zabbix\outils\nettoyage-windows.ps1"
$ErrorActionPreference = "SilentlyContinue"
function Libre { [math]::Round((Get-PSDrive C).Free/1GB,2) }
$avant = Libre
Write-Host "Espace libre sur C: avant : $avant Go"
$rep = Read-Host "Confirmer le nettoyage ? (o/n)"
if ($rep -ne 'o') { Write-Host "Annule, rien n'a ete supprime."; return }

Write-Host "1/6 Fichiers temporaires de l'utilisateur..."
Get-ChildItem $env:TEMP -Force | Remove-Item -Recurse -Force
Write-Host "2/6 Fichiers temporaires de Windows..."
Get-ChildItem "$env:SystemRoot\Temp" -Force | Remove-Item -Recurse -Force
Write-Host "3/6 Corbeille..."
Clear-RecycleBin -Force
Write-Host "4/6 Cache de Windows Update..."
Stop-Service wuauserv, bits -Force
Get-ChildItem "$env:SystemRoot\SoftwareDistribution\Download" -Force | Remove-Item -Recurse -Force
Start-Service wuauserv, bits
Write-Host "5/6 Cache d'optimisation de distribution..."
Delete-DeliveryOptimizationCache -Force
Write-Host "6/6 Anciens composants Windows (DISM, quelques minutes)..."
Dism.exe /Online /Cleanup-Image /StartComponentCleanup | Out-Null

$apres = Libre
Write-Host ""
Write-Host "Espace libre sur C: apres : $apres Go (gagne : $([math]::Round($apres-$avant,2)) Go)" -ForegroundColor Green
"Nettoyage du $(Get-Date -Format 'yyyy-MM-dd HH:mm') : C: $avant Go -> $apres Go" | Out-File (Join-Path $PSScriptRoot "nettoyage-windows.txt") -Encoding utf8

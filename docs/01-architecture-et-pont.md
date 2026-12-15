# 01 · Architecture et pont eNSP ↔ VM

## Objectif de l'étape

Faire dialoguer deux mondes qui ne se voient pas par défaut : les 25 routeurs émulés par eNSP et une VM Debian
qui héberge Zabbix, rsyslog et Python. Tout tient sur un seul PC Windows 11 (Ryzen 7, 16 Go de RAM).

## Vue d'ensemble

```mermaid
flowchart TB
    subgraph WIN["Windows 11"]
        NAV["Navigateur<br/>http://192.168.56.10/zabbix"]
        PS["PowerShell<br/>ssh freddy@192.168.56.10"]
        subgraph ENSP["eNSP"]
            CLOUD["Cloud<br/>port 1 : vers R21<br/>port 2 : UDP 30000"]
            R21["R21 GE0/0/2<br/>10.99.0.2/24"]
            RESTE["24 autres routeurs<br/>OSPF 6 areas"]
        end
        subgraph VBOX["VirtualBox 7.2"]
            subgraph VM["VM Debian 12 « supervision »"]
                N1["enp0s3 : NAT<br/>(Internet, apt)"]
                N2["enp0s8 : Host-Only<br/>192.168.56.10"]
                N3["enp0s9 : UDPTunnel<br/>10.99.0.10"]
            end
        end
    end
    NAV --> N2
    PS --> N2
    N3 <-->|"UDP 127.0.0.1<br/>30001 ↔ 30000"| CLOUD
    CLOUD --- R21
    R21 --- RESTE
```

La VM a trois cartes, chacune avec un seul rôle :

| Carte | Mode VirtualBox | Adresse | Rôle |
| --- | --- | --- | --- |
| 1 `enp0s3` | NAT | DHCP | Internet (installation des paquets) |
| 2 `enp0s8` | Host-Only | 192.168.56.10/24 | Accès depuis Windows : SSH et interface web Zabbix |
| 3 `enp0s9` | Generic, pilote UDPTunnel | 10.99.0.10/24 | Réseau des routeurs : SNMP, syslog, telnet, ping |

## Théorie : plan d'adressage de supervision

Dans un vrai réseau d'opérateur, on ne supervise pas un routeur par l'adresse d'une de ses interfaces physiques :
si cette interface tombe, le routeur paraît mort alors qu'il fonctionne. On lui donne une **loopback**, une interface
logique toujours *up*, annoncée dans le protocole de routage. Elle reste joignable tant qu'**au moins un chemin** existe.

- Chaque routeur RX reçoit `LoopBack0 = 1.255.0.X/32` (R21 → 1.255.0.21), annoncée dans son area OSPF.
- Zabbix interroge `1.255.0.X` en SNMP et en ping.
- Les routeurs émettent leur syslog avec `info-center loghost source LoopBack0` : l'adresse source est stable,
  ce qui permet à rsyslog de filtrer et à l'analyse d'attribuer chaque ligne au bon routeur.
- Le réseau `10.99.0.0/24` entre R21 et la VM est annoncé en area 0, avec `silent-interface` sur GE0/0/2 :
  on publie le réseau sans envoyer d'hellos OSPF vers la VM.
- La VM n'exécute pas OSPF. Une route statique suffit : `ip route add 1.0.0.0/8 via 10.99.0.2`.

```mermaid
flowchart LR
    VM["VM 10.99.0.10"] -->|"route 1.0.0.0/8"| R21["R21<br/>10.99.0.2"]
    R21 -->|"OSPF area 0"| COEUR["Anneau R21-R25"]
    COEUR -->|"ABR R4, R7, R11, R14, R17"| AREAS["Areas 1 à 5"]
    AREAS -.->|"réponse vers 10.99.0.10<br/>(réseau appris en OSPF)"| VM
```

Le chemin retour fonctionne parce que chaque routeur apprend `10.99.0.0/24` par OSPF. C'est ce que vérifie le
premier test : `ping 1.255.0.13` depuis la VM doit répondre, même si R13 est à quatre sauts.

## Le piège du Cloud eNSP

Le montage classique relie le Cloud eNSP à la carte Host-Only de VirtualBox. Le Cloud repose sur un plugin
(`eNSP_Cloud_Plugin.dll`) 32 bits qui capture et injecte des trames par `Packet.dll`, la bibliothèque de WinPcap.

| Essai | Résultat observé | Explication |
| --- | --- | --- |
| WinPcap 4.1.3 | La carte apparaît dans le Cloud, mais aucun paquet ne passe | WinPcap n'est plus maintenu depuis 2013 et son pilote (NDIS 5) date d'avant Windows 10. Ici, il capturait mais n'injectait rien |
| Npcap, mode compatible WinPcap | La carte n'apparaît plus dans la liste du Cloud | Le plugin 32 bits ne retrouve pas les noms de cartes exposés par Npcap |

Plutôt que de forcer la capture sur une carte, on supprime la carte de l'équation : le Cloud sait aussi ouvrir un
**port UDP** (une trame Ethernet par datagramme), et VirtualBox sait raccorder une carte réseau à un **tunnel UDP**.
Les deux parlent le même langage : des trames Ethernet encapsulées dans de l'UDP sur `127.0.0.1`.

```mermaid
sequenceDiagram
    participant Z as Zabbix (VM, enp0s9)
    participant VB as VirtualBox UDPTunnel
    participant C as Cloud eNSP (port 2)
    participant R as R21 GE0/0/2
    Z->>VB: trame Ethernet (SNMP GET vers 1.255.0.13)
    VB->>C: UDP 127.0.0.1:30001 → 127.0.0.1:30000
    C->>R: trame remise sur le port 1 du Cloud
    R-->>C: réponse (routée depuis R13 par OSPF)
    C-->>VB: UDP 30000 → 30001
    VB-->>Z: trame Ethernet
```

Réglages exacts : [`configs/vm-carte3-udptunnel.txt`](../configs/vm-carte3-udptunnel.txt).

## Mémoire du PC

25 routeurs AR et une VM sur 16 Go, c'est juste. Le premier essai a fait planter eNSP (« manque de mémoire ») :
la mémoire *engagée* (commit charge) avait atteint la limite RAM + fichier d'échange, fixé à 8 Go. Corrections :

1. Fichier d'échange de C: porté à 16 à 24 Go.
2. VM réduite à 2 Go de RAM et lancée sans fenêtre (`VBoxManage startvm supervision --type headless`).
3. Dans eNSP, ne démarrer que les routeurs (pas les PC ni les switchs).

Scripts : [`outils/analyse-memoire.ps1`](../outils/analyse-memoire.ps1), [`outils/nettoyage-windows.ps1`](../outils/nettoyage-windows.ps1).

## Vérifications de fin d'étape

| Test | Où le taper | Résultat attendu |
| --- | --- | --- |
| `ping 10.99.0.2` | VM (SSH) | R21 répond |
| `ping 1.255.0.13` | VM (SSH) | R13 répond, à travers le cœur et l'ABR R14 |
| `display ip routing-table 10.99.0.0` | Console R13 | Route OSPF vers le réseau de la VM |
| `http://192.168.56.10/zabbix` | Navigateur Windows | Page de connexion Zabbix |

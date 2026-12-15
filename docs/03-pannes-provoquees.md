# 03 · Pannes provoquées

## Pourquoi provoquer des pannes

Pour savoir si une méthode de détection fonctionne, il faut connaître la réponse à l'avance. Dans un réseau réel,
on ne sait jamais exactement quand une panne a commencé ni si toutes ont été vues. Ici, chaque panne est déclenchée
par un script qui note son début et sa fin à la seconde : c'est la **vérité terrain** (`data/pannes.csv`).
C'est le principe de l'**injection de fautes** (ou *chaos engineering*) : on casse volontairement, de façon
contrôlée et réversible, pour mesurer la réaction du système de supervision.

```mermaid
flowchart LR
    S["provoquer_pannes.py"] -->|"1. telnet : shutdown"| R["Routeur"]
    S -->|"2. note le début"| CSV[("data/pannes.csv")]
    R -->|"syslog, SNMP"| Z["Zabbix et rsyslog"]
    S -->|"3. attend la durée prévue"| S
    S -->|"4. telnet : undo shutdown"| R
    S -->|"5. note la fin"| CSV
    CSV -->|"comparé aux détections"| A["analyser_pannes.py"]
    Z -->|"extraire_donnees.py"| A
```

## Théorie : ce qui se passe dans OSPF quand un lien tombe

OSPF est un protocole à **état de liens** : chaque routeur connaît la carte complète de son area (la LSDB) et
calcule lui-même le plus court chemin (algorithme de Dijkstra, ou SPF).

```mermaid
sequenceDiagram
    participant A as R21
    participant B as R25
    participant N as Autres routeurs de l'area 0
    Note over A: shutdown Ethernet0/0/1
    A->>A: interface down → voisin R25 perdu immédiatement
    B->>B: perte de porteuse → voisin R21 perdu
    A->>N: nouvelle LSA routeur (lien R21-R25 retiré)
    B->>N: nouvelle LSA routeur
    N->>N: calcul SPF, nouvelles routes via R23 et R24
    Note over A,N: reconvergence en quelques secondes
    Note over A: undo shutdown
    A->>B: hellos toutes les 10 s
    A->>B: Init → 2-Way → ExStart → Exchange → Loading → Full
    A->>N: LSA mises à jour, retour au chemin initial
```

| Paramètre (valeurs par défaut Huawei sur Ethernet) | Valeur | Effet |
| --- | --- | --- |
| Hello interval | 10 s | Fréquence des messages de maintien du voisinage |
| Dead interval | 40 s | Délai sans hello avant de déclarer un voisin mort |
| Type de réseau | Broadcast | Élection DR/BDR, avec une attente pouvant aller jusqu'au dead interval |

Deux cas à bien distinguer :

- **Interface coupée (`shutdown`) ou perte de porteuse** : le routeur le sait tout de suite et retire le voisin sans
  attendre. C'est ce qui se passe ici, car dans eNSP les deux extrémités d'un câble voient la coupure.
- **Panne silencieuse** (un switch entre les deux, un voisin bloqué) : il faut attendre le dead interval de 40 s.
  En production, on ajoute **BFD** pour détecter la perte en moins d'une seconde.

Pendant la reconvergence, le trafic prend un chemin plus long. Le temps de réponse augmente, ce qui explique les
alarmes « High ICMP ping response time » sur des routeurs éloignés de la panne.

## Les quatre scénarios

```mermaid
flowchart TB
    subgraph C["Area 0 : anneau du cœur (Antananarivo)"]
        R21 ---|"① lien_coeur"| R25
        R25 --- R22 --- R24 --- R23 --- R21
    end
    R21 --- R4["R4 (ABR area 1)"]
    R25 --- R7["R7 (ABR area 2)"]
    R22 --- R11["R11 (ABR area 3)"]
    R24 --- R17["R17 (ABR area 4)"]
    R23 --- R14["R14 (ABR area 5)"]
    R17 ---|"③ lien_instable"| R18
    R17 --- R19 --- R20 --- R18
    R14 ---|"④"| R13
    R15 ---|"④"| R13
    R14 --- R16["R16 (Toliara)"]
    R15 --- R16
    VM["VM"] -.->|"② pic_trafic"| R21
    R21 -.-> R23 -.-> R14 -.-> R16
```

| Scénario | Action exacte | Durée | Ce qui doit se voir | Théorie |
| --- | --- | --- | --- | --- |
| ① `lien_coeur` | `shutdown` de R21 Ethernet0/0/1 (lien R21-R25) | 5 min | Link down sur R21 et R25, reroutage par R23, latence en hausse vers l'area 2 | L'anneau du cœur a un chemin de secours : pas de coupure de service, seulement un chemin plus long |
| ② `pic_trafic` | 4 `ping -s 1400 -i 0.2` en parallèle depuis la VM vers R16 | 3 min | Hausse du débit sur R21, R23, R14 et R16, aucune alarme | Environ 4 × 5 paquets/s × 1 428 octets × 8 ≈ 230 kbit/s dans chaque sens. Aucun déclencheur ne surveille le débit |
| ③ `lien_instable` | 5 coupures de 20 s de R17 Ethernet0/0/1 (lien R17-R18), 40 s entre deux | environ 4 min 20 s | Rafale de syslog (interface, voisin OSPF), Link down seulement si un relevé tombe pendant une coupure | Lien qui « bagote » (*flapping*) : chaque retour impose une nouvelle adjacence OSPF |
| ④ `routeur_isole` | R13 coupé de ses deux voisins (R14 E0/0/1 et R15 E0/0/0) | 5 min | Link down sur R14 et R15, puis R13 injoignable environ 2 min plus tard | Plus aucun chemin vers la loopback de R13 : le ping et le SNMP échouent |

### Calcul du ping de charge

`ping -s 1400` envoie 1 400 octets de données, plus 8 octets d'en-tête ICMP et 20 octets d'en-tête IP :
1 428 octets par paquet. `-i 0.2` envoie 5 paquets par seconde (0,2 s est le minimum autorisé sans être root).
Quatre pings en parallèle : 4 × 5 × 1 428 × 8 = **228 480 bit/s**, et autant pour les réponses.

### Pourquoi un lien instable échappe au polling

Avec un relevé d'état toutes les 60 s et une coupure de 20 s, la probabilité qu'un relevé tombe pendant une coupure
donnée vaut 20 / 60 = 1/3. Sur 5 coupures indépendantes : 1 − (2/3)⁵ ≈ **87 %** de chances d'en voir au moins une.
En pratique, Zabbix a vu 2 des 3 liens instables, et il ne pouvait pas en voir la durée réelle. Le syslog, lui,
journalise chaque coupure.

## Le script de pannes

[`scripts/provoquer_pannes.py`](../scripts/provoquer_pannes.py) se connecte en **telnet** aux quatre routeurs
concernés (R21, R17, R14, R15), avec un compte local dédié (`pannes`, niveau 15).

Configuration des routeurs : [`configs/phase5-telnet-pannes.txt`](../configs/phase5-telnet-pannes.txt).
Deux détails ont été nécessaires :

1. **Fin de ligne `\r\n`** : la console VRP attend un retour chariot. Avec `\n` seul, le nom d'utilisateur était refusé.
2. **`user privilege level 15` sous `user-interface vty 0 4`** : sans cette ligne, la session telnet arrivait au
   niveau 0, et `system-view` répondait « Unrecognized command ».

Sécurités du script :

- Le mot de passe est demandé au clavier (`getpass`) et n'est jamais écrit.
- `test` vérifie la connexion aux 4 routeurs sans rien couper.
- `--dry-run` affiche les commandes sans les envoyer.
- En cas d'interruption (Ctrl+C, erreur), un bloc `try/finally` rétablit les interfaces.
- Telnet transmet tout en clair : acceptable dans un lab isolé, à remplacer par SSH (STelnet) en production.

## La campagne du 14 décembre 2026

`provoquer_pannes.py campagne --tours 3 --calme 8` : les 4 scénarios, 3 fois, avec 8 minutes de calme entre deux
pannes. Le calme laisse le réseau revenir à son état normal et donne à l'analyse des minutes « normales » de référence.

```mermaid
gantt
    title Campagne du 14 décembre 2026 (heure de Madagascar)
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section Tour 1
    1 lien_coeur        :crit, 11:56:23, 300s
    2 pic_trafic        :active, 12:09:22, 180s
    3 lien_instable     :12:20:21, 262s
    4 routeur_isole     :crit, 12:32:42, 303s
    section Tour 2
    5 lien_coeur        :crit, 12:45:44, 300s
    6 pic_trafic        :active, 12:58:43, 180s
    7 lien_instable     :13:09:42, 260s
    8 routeur_isole     :crit, 13:22:02, 302s
    section Tour 3
    9 lien_coeur        :crit, 13:35:03, 300s
    10 pic_trafic       :active, 13:48:02, 180s
    11 lien_instable    :13:59:01, 261s
    12 routeur_isole    :crit, 14:11:21, 303s
```

Avant la campagne, à 11 h 10, le lab entier a été redémarré : 25 alarmes « Unavailable by ICMP ping » puis
25 alarmes « restarted » (capture 04). Ce redémarrage n'est pas une panne provoquée. L'analyse commence donc
30 minutes avant la première panne, à 11 h 26.

## Ce que Zabbix a réellement levé

| Panne | Alarmes Zabbix observées (heure d'ouverture) |
| --- | --- |
| 1 lien_coeur | Link down R21 (11:56:32) et R25 (11:56:37), puis ping lent R5 (12:00:39) |
| 2 pic_trafic | aucune |
| 3 lien_instable | aucune pendant la panne. Ping lent R20 à 12:27:54 et 12:29:54, 3 min après la fin |
| 4 routeur_isole | Link down R14 (12:32:52) et R15 (12:32:54), R13 injoignable (12:34:48) |
| 5 lien_coeur | Link down R25 seulement (12:46:37) : l'alarme R21 de la panne 1 était restée ouverte jusqu'à 13:01. Ping lent R5 (12:50:40) |
| 6 pic_trafic | aucune |
| 7 lien_instable | Link down R18 (13:09:51) |
| 8 routeur_isole | Link down R14 et R15, puis R13 injoignable |
| 9 lien_coeur | Link down R21 et R25 (13:35:32), ping lent R5 (13:39:40) |
| 10 pic_trafic | aucune |
| 11 lien_instable | Link down R17 (13:59:11) |
| 12 routeur_isole | Link down R14 et R15, puis R13 injoignable |

Lecture d'expert :

- **R5 (Antsiranana, area 2)** signale un ping lent environ 4 minutes après chaque coupure du cœur. Le déclencheur
  du modèle calcule une **moyenne sur 5 minutes** du temps de réponse : il réagit tard, et seulement à une hausse qui
  dure. Le chemin de la VM vers l'area 2 passait par R21-R25 ; après la coupure, il fait le tour de l'anneau.
- **R13 injoignable arrive environ 2 minutes après les Link down** : le déclencheur demande plusieurs pings
  consécutifs perdus avant de s'ouvrir, pour éviter les fausses alarmes.
- **R20 ping lent après la panne 3** : R20 est dans l'area 4, derrière R18. Les reconstructions successives de
  l'adjacence R17-R18 ont pu rallonger ou perturber ses routes. Ces deux alarmes arrivent 3 min 11 s après la fin de la panne.
- **L'alarme Link down de R21 ouverte de 11:56 à 13:01** : elle aurait dû se fermer vers 12:01. La cause n'a pas
  été élucidée (à vérifier dans *Latest data* de R21 lors d'une prochaine campagne). Elle explique que la panne 5
  n'ait produit qu'une alarme, sur R25.

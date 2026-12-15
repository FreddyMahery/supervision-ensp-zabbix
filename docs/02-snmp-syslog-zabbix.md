# 02 · SNMP, syslog et Zabbix

## Objectif de l'étape

Faire remonter deux types d'information vers la VM :

- des **mesures** que Zabbix va chercher à intervalle régulier (SNMP, ping) ;
- des **événements** que les routeurs envoient d'eux-mêmes quand quelque chose change (syslog).

```mermaid
flowchart LR
    subgraph R["Routeur Huawei (VRP)"]
        AG["Agent SNMP<br/>UDP 161"]
        IC["info-center<br/>(syslog)"]
    end
    subgraph VM["VM supervision"]
        ZS["Zabbix server<br/>poller SNMP + ICMP"]
        DB[("MariaDB<br/>historique, tendances")]
        WEB["Interface web<br/>Apache + PHP"]
        RS["rsyslog<br/>UDP 514"]
        LOG["/var/log/ensp/routeurs.log"]
    end
    ZS -->|"GET / GETBULK toutes les 1 à 3 min"| AG
    AG -->|"réponse : valeurs des OID"| ZS
    ZS --> DB --> WEB
    IC -->|"message dès l'événement"| RS --> LOG
```

## Théorie SNMP

**SNMP** (*Simple Network Management Protocol*) est le protocole standard de lecture des équipements réseau.
Le superviseur (*manager*, ici Zabbix) interroge l'**agent** du routeur sur le port UDP 161.

| Notion | Explication | Dans ce projet |
| --- | --- | --- |
| **MIB** | Dictionnaire des valeurs lisibles, organisé en arbre | IF-MIB (interfaces), SNMPv2-MIB (système), MIB Huawei |
| **OID** | Adresse d'une valeur dans l'arbre | `1.3.6.1.2.1.2.2.1.8.<index>` = `ifOperStatus` d'une interface |
| **GET / GETNEXT / GETBULK** | Lire une valeur, la suivante, ou un bloc | Zabbix utilise GETBULK pour aller vite |
| **Trap** | Message envoyé par l'agent sans être interrogé (UDP 162) | Non utilisé : on a préféré le syslog pour les événements |
| **v2c** | Version avec compteurs 64 bits, authentifiée par une *communauté* | Communauté en lecture seule, macro `{$SNMP_COMMUNITY}` |
| **v3** | Authentification et chiffrement par utilisateur | Ce qu'il faudrait en production |

> **Sécurité.** En v2c, la communauté circule en clair : c'est un mot de passe visible par toute personne qui
> écoute le réseau. En production : SNMPv3 *authPriv*, ACL limitant l'agent à l'adresse du superviseur,
> communauté en lecture seule. Dans ce dépôt, la communauté est remplacée par `<COMMUNAUTE>`.

### Les OID qui comptent pour la détection de pannes

| Objet IF-MIB | OID | Valeur |
| --- | --- | --- |
| `ifOperStatus` | 1.3.6.1.2.1.2.2.1.8 | 1 = up, 2 = down (état réel du lien) |
| `ifAdminStatus` | 1.3.6.1.2.1.2.2.1.7 | 1 = up, 2 = down (`shutdown` configuré) |
| `ifHCInOctets` | 1.3.6.1.2.1.31.1.1.1.6 | Octets reçus, compteur 64 bits |
| `ifHCOutOctets` | 1.3.6.1.2.1.31.1.1.1.10 | Octets émis, compteur 64 bits |
| `sysUpTime` | 1.3.6.1.2.1.1.3 | Temps depuis le démarrage, en centièmes de seconde |

### D'un compteur à un débit

Un routeur ne donne pas un débit : il donne un **compteur** d'octets qui ne fait que croître. Le débit se calcule
entre deux relevés :

```
débit (bit/s) = (compteur_t2 − compteur_t1) × 8 / (t2 − t1)
```

Exemple : 2 250 000 octets de plus en 180 s → 2 250 000 × 8 / 180 = **100 kbit/s**.

Deux conséquences importantes pour l'analyse :

1. **Le débit est une moyenne sur l'intervalle.** Un pic de 30 s dans un relevé de 3 minutes est « dilué » sur
   3 minutes. On ne peut pas dater le pic plus finement que l'intervalle.
2. **Compteurs 32 bits contre 64 bits.** Un compteur 32 bits (`ifInOctets`) repasse à zéro après 2³² octets,
   soit environ 34 Gbit : à 1 Gbit/s, il boucle toutes les 34 s. Il faut les compteurs 64 bits (`ifHC…`), ce
   qu'utilise le modèle Zabbix.

```mermaid
sequenceDiagram
    participant Z as Zabbix
    participant R as Routeur
    Z->>R: GET ifHCInOctets.3 (t = 0 s)
    R-->>Z: 1 000 000 000
    Note over Z: première valeur : pas encore de débit
    Z->>R: GET ifHCInOctets.3 (t = 180 s)
    R-->>Z: 1 002 250 000
    Note over Z: prétraitement « Change per second » × 8<br/>→ 100 000 bit/s, daté à t = 180 s
```

C'est ce dernier point qui a demandé une correction : Zabbix date le débit au **second** relevé. L'analyse le
reporte sur toutes les minutes de l'intervalle (voir [guide 04](04-detection-et-correlation.md)).

### Polling contre événements

| | Polling SNMP | Syslog (ou trap) |
| --- | --- | --- |
| Qui parle | Le superviseur demande | Le routeur envoie |
| Délai | Jusqu'à un intervalle de collecte | Quasi immédiat |
| Événement court (20 s) | Souvent manqué si l'intervalle est de 60 s | Toujours journalisé |
| Fiabilité du transport | Le superviseur sait qu'il n'a pas eu de réponse | UDP : un message perdu est perdu sans trace |
| Usage | Mesures, tendances, état | Changements d'état, erreurs, connexions |

Les deux sont complémentaires, et les résultats le montrent : les liens instables (coupures de 20 s) sont vus
grâce au syslog.

## Théorie syslog

Le **syslog** (RFC 3164, puis RFC 5424) transporte des messages texte, en UDP 514 par défaut. Chaque message
porte une **facilité** (qui l'émet) et une **sévérité** de 0 à 7 :

| Code | Sévérité | Exemple sur un routeur |
| --- | --- | --- |
| 0 | Emergency | Système inutilisable |
| 1 | Alert | Action immédiate requise |
| 2 | Critical | Panne matérielle |
| 3 | Error | Erreur d'interface |
| 4 | Warning | Voisin OSPF perdu |
| 5 | Notice | Interface up / down |
| 6 | Informational | Commande tapée (`SHELL/CMDRECORD`) |
| 7 | Debug | Débogage |

Sur Huawei VRP, le module `info-center` gère les journaux :

```
info-center enable
info-center loghost source LoopBack0
info-center loghost 10.99.0.10
```

Côté VM, rsyslog reçoit et trie ([`configs/vm-rsyslog-ensp.conf`](../configs/vm-rsyslog-ensp.conf)) :

- seules les adresses `1.x` (loopbacks) et `10.99.0.x` sont gardées, dans `/var/log/ensp/routeurs.log` ;
- chaque ligne est datée à sa **réception** (`timegenerated`) et non à l'heure du routeur, car les horloges des
  routeurs eNSP dérivent et ne sont pas synchronisées (pas de NTP dans le lab).

> **Attention.** Le message `SHELL/CMDRECORD` journalise chaque commande tapée, y compris celles qui contiennent un
> mot de passe ou la communauté SNMP. Le syslog brut ne doit **jamais** être publié. Le dépôt ne contient que des
> comptages par minute (`data/syslog_minute.csv`).

## Théorie Zabbix

```mermaid
flowchart TB
    T["Modèle<br/>« Huawei VRP by SNMP »"] --> H["Hôte R21<br/>interface SNMP 1.255.0.21"]
    H --> D["Règle de découverte (LLD)<br/>parcourt ifTable"]
    D --> P["Prototypes d'éléments<br/>net.if.in[…], net.if.status[…]"]
    P --> I["Éléments réels<br/>un par interface"]
    I --> HI[("Historique")]
    I --> TR["Déclencheurs<br/>« Link down », « Unavailable by ICMP ping »"]
    TR --> PB["Problèmes<br/>(ouverture, résolution)"]
    PB --> TB["Tableau de bord, carte"]
    M["Macro globale<br/>{$SNMP_COMMUNITY}"] -.-> H
    TG["Tags<br/>region, zone, role"] -.-> H
```

| Notion | Rôle | Dans ce projet |
| --- | --- | --- |
| **Hôte** | Un équipement supervisé | 25 hôtes R1 à R25, groupe « Routeurs eNSP » |
| **Interface** | Comment joindre l'hôte | SNMP v2c sur la loopback `1.255.0.X`, port 161 |
| **Modèle** | Ensemble réutilisable d'éléments et de déclencheurs | « Huawei VRP by SNMP » seul (il inclut déjà le ping ICMP) |
| **Découverte (LLD)** | Crée automatiquement un élément par interface trouvée | Interfaces Ethernet et GigabitEthernet de chaque routeur |
| **Élément** | Une mesure collectée | État toutes les 1 min, débits toutes les 3 min (valeurs du modèle) |
| **Prétraitement** | Transformation à la réception | « Change per second » puis × 8 pour les débits |
| **Déclencheur** | Expression qui ouvre un problème | Link down, ping injoignable, temps de ping élevé, redémarrage |
| **Macro** | Variable | `{$SNMP_COMMUNITY}` définie une seule fois, au niveau global |
| **Tags** | Étiquettes de filtrage et de regroupement | `region`, `zone`, `role` (cœur, ABR, interne) |
| **API** | JSON-RPC sur `/zabbix/api_jsonrpc.php` | Création des hôtes, de la carte et du tableau de bord par script |

Le déclencheur « Link down » du modèle s'ouvre quand l'état vaut 2 (*down*) **et** vient de changer. Il ne s'ouvre
donc que si le relevé tombe pendant la coupure : c'est la limite du polling vue plus haut.

## Ce qui a été fait, dans l'ordre

1. Installation de Zabbix 7.0 LTS (serveur, interface web, MariaDB, Apache) dans la VM ; génération des locales
   `en_US` et `fr_FR` (sans elles, la page de configuration bloque) ; changement du mot de passe Admin.
2. Phase 3 : R21, R24 et R17 configurés à la main ([`configs/phase3-R21-R24-R17.txt`](../configs/phase3-R21-R24-R17.txt)),
   ajoutés dans Zabbix, vérification que les données arrivent (captures 07 et 08).
3. Phase 4 : les 22 autres routeurs ([`configs/phase4-22-routeurs.txt`](../configs/phase4-22-routeurs.txt)) et les
   25 hôtes créés par [`scripts/creer_hotes_zabbix.py`](../scripts/creer_hotes_zabbix.py) avec leurs tags (capture 09).
4. Carte « Reseau national » (25 routeurs, 30 liens) et tableau de bord créés par
   [`scripts/creer_carte_dashboard.py`](../scripts/creer_carte_dashboard.py) (captures 01 à 03).

## Versions

- Zabbix **7.0 LTS** (7.0.32 dans la VM). Support complet jusqu'au 30 juin 2027, support limité jusqu'au 30 juin 2029.
- Zabbix **8.0 LTS** est sorti en novembre 2026. Le projet reste en 7.0 : le modèle Huawei et l'API utilisée ont été
  testés sur cette version. Une migration vers 8.0 serait une bonne suite.

Source : [Zabbix Release Lifecycle](https://www.zabbix.com/life_cycle_and_release_policy).

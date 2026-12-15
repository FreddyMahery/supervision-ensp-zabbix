# Supervision d'un réseau OSPF de 25 routeurs avec Zabbix, et détection des pannes en Python

Ce projet supervise le réseau national de 25 routeurs Huawei construit dans
[huawei-ensp-ospf-labs (projet 2)](https://github.com/FreddyMahery/huawei-ensp-ospf-labs/tree/main/projets/02-madagascar-ospf-multiarea).
Zabbix collecte les mesures en SNMP, les routeurs envoient leur syslog, puis j'ai provoqué 12 pannes connues
(lien coupé, routeur isolé, pic de trafic, lien instable). Un script Python les détecte et regroupe les alarmes.
Chaque panne est horodatée dans `data/pannes.csv`, ce qui permet de **mesurer** ce que chaque méthode trouve vraiment.

**En bref** : 25 routeurs supervisés · 12 pannes provoquées · 86 % des minutes signalées par l'IA tombent dans une panne
(41 % au hasard) · 21 alarmes regroupées en 12 incidents.

[Résultats](#résultats) · [Architecture](#architecture) · [Guides pas à pas](docs/README.md) · [Limites](#limites) ·
[Reproduire](#reproduire) · [Captures](#captures) · [Page du projet dans mon portfolio](https://freddy-mahery-nomena.netlify.app/projets/supervision-ensp.html)

![Tableau de bord Zabbix « Réseau national »](captures/02-dashboard-reseau-national.png)

## Résultats

12 pannes provoquées le 14 décembre 2026 entre 11 h 56 et 14 h 16 : 3 de chaque type, avec 8 minutes de calme entre deux.

| Méthode | Pannes détectées | Fausses alertes | Précision | Délai moyen de détection |
| --- | --- | --- | --- | --- |
| Règle de seuil (moyenne + 3 σ de l'heure précédente) | 8 / 12 | 0 | 79 % des minutes signalées | 26 s |
| **IsolationForest** (scikit-learn, fenêtres de 1 min) | **11 / 12** | **0** | **86 %** des minutes signalées | 42 s |
| Alarmes Zabbix brutes (modèle « Huawei VRP by SNMP ») | 8 / 12 | 0 | 20 alarmes sur 21 | 24 s |

La précision se lit par rapport au hasard : 41 % des minutes de la campagne sont en panne.

| Scénario | Seuil | IsolationForest | Alarmes Zabbix |
| --- | --- | --- | --- |
| Lien du cœur R21-R25 coupé 5 min | 2 / 3 | 2 / 3 | 3 / 3 |
| Pic de trafic vers Toliara, 3 min | 2 / 3 | **3 / 3** | 0 / 3 |
| Lien R17-R18 instable (5 coupures de 20 s) | 1 / 3 | **3 / 3** | 2 / 3 |
| Routeur R13 isolé 5 min | 3 / 3 | 3 / 3 | 3 / 3 |

| Regroupement des alarmes | Avant | Après |
| --- | --- | --- |
| Éléments à traiter pendant la campagne | 21 alarmes | 12 incidents (−43 %) |
| Par panne détectée | 2,5 alarmes | 1,5 incident |

Ce que montrent ces chiffres :

- **Le résultat solide est la précision, pas le décompte.** Les pannes et leurs fenêtres de tolérance couvrent 88 %
  de la campagne : un détecteur au hasard qui signale autant de minutes qu'IsolationForest « trouve » 10 pannes sur 12
  en moyenne, avec 1,7 fausse alerte. IsolationForest fait mieux (11 / 12, aucune fausse alerte ; 6 % de chances
  d'y arriver au hasard), et surtout 86 % de ses minutes tombent dans une panne, contre 41 % au hasard.
  Ce contrôle est calculé par le script et détaillé dans le [guide 04](docs/04-detection-et-correlation.md#étape-6--relecture-critique-et-contrôle-par-le-hasard).
- **Les pics de trafic n'existent pas pour Zabbix** : aucune alarme ne surveille le débit. Le modèle les voit tous les trois.
- **Une coupure de 20 s échappe souvent à un relevé SNMP toutes les minutes.** Le syslog la voit, et c'est lui qui permet au modèle de trouver les 3 liens instables.
- **La règle de seuil se dégrade au fil de la campagne** : chaque panne gonfle l'écart-type de l'heure suivante, et la règle devient aveugle (le 3ᵉ pic de trafic passe sous le seuil).
- **Les deux approches se complètent** : la seule panne ratée par le modèle (5ᵉ, coupure du cœur) est vue par Zabbix.
- **Le regroupement** fusionne les alarmes d'une même panne nées à moins de 2 minutes sur des routeurs voisins. R13 isolé donne 3 alarmes (R13 injoignable, Link down sur R14 et R15) et 1 seul incident.

![Chronologie : pannes (zones rouges), mesures et détections minute par minute](resultats/chronologie.png)

Le détail est dans [`resultats/resultats.md`](resultats/resultats.md) (sensibilité à la contamination, contrôle par le hasard, tolérances),
[`resultats/detections.csv`](resultats/detections.csv) et [`resultats/incidents.csv`](resultats/incidents.csv).

## Documentation pas à pas

Chaque étape est expliquée, avec la théorie utile et des schémas, dans [`docs/`](docs/README.md) :

1. [Architecture et pont eNSP ↔ VM](docs/01-architecture-et-pont.md) : adressage de supervision, piège du Cloud eNSP, tunnel UDP
2. [SNMP, syslog et Zabbix](docs/02-snmp-syslog-zabbix.md) : MIB et OID, compteurs et débits, polling contre événements, modèles et déclencheurs
3. [Pannes provoquées](docs/03-pannes-provoquees.md) : convergence OSPF, les 4 scénarios, déroulé de la campagne, alarmes observées
4. [Détection et corrélation](docs/04-detection-et-correlation.md) : score z, IsolationForest, évaluation, contrôle par le hasard, union-find
5. [Captures et dépannage](docs/05-captures-et-depannage.md) : comment refaire chaque capture, journal des problèmes résolus

## Compétences démontrées

| Domaine | Ce qui est montré |
| --- | --- |
| **Supervision Zabbix 7.0 LTS** | Installation (MariaDB, Apache), modèle SNMP Huawei, macros globales, carte réseau, tableau de bord |
| **SNMP et syslog sur Huawei VRP** | `snmp-agent` v2c, loopbacks de supervision annoncées en OSPF, `info-center loghost` avec source LoopBack0 |
| **Linux** | VM Debian 12, rsyslog (filtre, gabarit horodaté à la réception), réseau à 3 cartes, routes statiques |
| **Automatisation** | API Zabbix en Python (`zabbix_utils`) : 25 hôtes, carte et tableau de bord créés par script |
| **Tests de panne** | Script qui coupe et rétablit les interfaces par telnet et écrit la vérité terrain (`pannes.csv`) |
| **Data science** | Caractéristiques par minute, règle de seuil contre IsolationForest, évaluation contre la vérité terrain |
| **Corrélation d'alarmes** | Regroupement par voisinage topologique (`data/liens.csv`) et proximité temporelle |
| **Esprit critique** | Évaluation contre la vérité terrain, puis contre un détecteur au hasard ; limites écrites |
| **Dépannage** | Pont eNSP ↔ VM impossible par carte Host-Only : diagnostic du plugin Cloud, contournement par tunnel UDP |

## Architecture

```mermaid
flowchart LR
    subgraph PC["PC Windows 11"]
      subgraph ENSP["eNSP : 25 routeurs AR (OSPF, 6 areas)"]
        R21["R21 (cœur)<br/>GE0/0/2 10.99.0.2"]
        AUTRES["R1 … R25<br/>loopback 1.255.0.X"]
        CLOUD["Cloud eNSP<br/>port UDP 30000"]
      end
      subgraph VM["VM Debian 12 (VirtualBox)"]
        ZBX["Zabbix 7.0<br/>SNMP v2c"]
        RSYS["rsyslog<br/>UDP 514"]
        PY["Python<br/>pannes + analyse"]
      end
    end
    AUTRES --- R21
    R21 --- CLOUD
    CLOUD <-->|"tunnel UDP 30000 ↔ 30001<br/>réseau 10.99.0.0/24"| VM
    ZBX -->|"interroge 1.255.0.X"| AUTRES
    AUTRES -->|"syslog source LoopBack0"| RSYS
    PY -->|"telnet : shutdown / undo shutdown"| AUTRES
    PY -->|"API"| ZBX
```

- **Adressage de supervision** : chaque routeur reçoit une loopback `1.255.0.X/32` (X = numéro du routeur), annoncée dans son area OSPF.
  Zabbix interroge cette adresse, qui reste joignable tant qu'un chemin existe, quel que soit le lien coupé.
- **Pont eNSP ↔ VM** : la VM rejoint le réseau par sa 3ᵉ carte (`enp0s9`, 10.99.0.10), en VirtualBox *UDPTunnel*, reliée au port UDP du Cloud eNSP.
  Elle a une route `1.0.0.0/8 via 10.99.0.2`. Windows garde l'accès à la VM par la carte Host-Only (192.168.56.10 : SSH et web).
- **Horodatage** : les horloges des routeurs émulés dérivent. rsyslog horodate donc chaque ligne à sa **réception** (`timegenerated`).

### Le piège du Cloud eNSP

Le guide classique relie le Cloud eNSP à la carte Host-Only de VirtualBox. Ici, aucun paquet ne passait. Le plugin
`eNSP_Cloud_Plugin.dll` est un binaire 32 bits qui dépend de `Packet.dll` : avec WinPcap, il n'injectait rien,
et avec Npcap, la carte n'apparaissait plus. La solution a été de supprimer la carte physique de l'équation : le Cloud
écoute sur un port UDP local, et la VM s'y raccorde avec le mode réseau *UDPTunnel* de VirtualBox.
Les commandes sont dans [`configs/vm-carte3-udptunnel.txt`](configs/vm-carte3-udptunnel.txt).

## Les pannes provoquées

[`scripts/provoquer_pannes.py`](scripts/provoquer_pannes.py) se connecte en telnet aux seuls routeurs concernés
(R21, R17, R14, R15, avec un compte local dédié), coupe puis rétablit l'interface, et ajoute une ligne à `data/pannes.csv`.

| Scénario | Action | Durée |
| --- | --- | --- |
| `lien_coeur` | `shutdown` de R21 Ethernet0/0/1 (lien R21-R25, area 0) | 5 min |
| `pic_trafic` | 4 `ping -s 1400 -i 0.2` en parallèle depuis la VM vers R16 (Toliara) | 3 min |
| `lien_instable` | 5 coupures de 20 s de R17 Ethernet0/0/1 (lien R17-R18, area 4), 40 s d'écart | ~4 min 20 |
| `routeur_isole` | R13 coupé de ses deux voisins (R14 E0/0/1 et R15 E0/0/0) | 5 min |

La campagne complète enchaîne les 4 scénarios 3 fois, avec 8 minutes de calme entre deux :
`provoquer_pannes.py campagne --tours 3 --calme 8` (environ 2 h 40). Si le script est interrompu, il rétablit les interfaces.

## L'analyse

1. **Extraction** ([`scripts/extraire_donnees.py`](scripts/extraire_donnees.py)) : historique Zabbix (débit et état des
   interfaces physiques, ping) et liste des problèmes, par l'API. Le syslog est réduit à des comptages par minute et par routeur.
   Les lignes `SHELL/CMDRECORD` sont écartées : ce sont les commandes du script de pannes, elles trahiraient la vérité terrain.
2. **Caractéristiques par minute** ([`scripts/analyser_pannes.py`](scripts/analyser_pannes.py)) : trafic total, trafic du lien
   le plus chargé, variation du trafic, interfaces down, changements d'état, routeurs injoignables, lignes syslog (total, OSPF, interfaces).
   Un débit SNMP est calculé entre deux relevés : il est reporté sur toutes les minutes de l'intervalle, et non daté au second relevé.
3. **Référence simple** : une minute est anormale si une caractéristique dépasse la moyenne + 3 écarts-types des 60 minutes précédentes.
4. **Modèle** : `IsolationForest` (300 arbres, contamination 0,15), non supervisé, sur toutes les minutes analysées.
5. **Évaluation** : les minutes anormales espacées de 2 minutes au plus forment une détection. Une panne est détectée si une
   détection tombe entre 3 minutes avant son début et 3 minutes après sa fin. Toute autre détection pendant la campagne est une fausse alerte.
6. **Regroupement** : deux alarmes Zabbix appartiennent au même incident si elles naissent à moins de 2 minutes d'intervalle,
   sur le même routeur ou sur deux routeurs voisins (`data/liens.csv`, 30 liens).

## Limites

- **12 pannes, c'est peu.** Les chiffres montrent des tendances, pas des performances garanties. Il n'y a pas de jeu de validation séparé.
- **Le protocole est indulgent.** Avec 8 minutes de calme entre deux pannes et 3 minutes de tolérance de chaque côté,
  presque toute la campagne est « proche d'une panne ». Sans tolérance avant le début des pannes, IsolationForest
  passe à 10 / 12 avec 2 fausses alertes (le seuil reste à 8 / 12 sans fausse alerte). Un test plus exigeant
  demanderait des pannes rares et irrégulières sur 24 heures.
- **Les délais sont approximatifs.** Le débit n'est connu qu'à 3 minutes près : un délai de 0 s signifie que la
  minute anormale commence au plus tard au début de la panne, pas que la détection est instantanée.
- **La tolérance de 3 minutes et le début de l'analyse ont été fixés après un premier passage sur les données réelles.** Le
  premier passage comptait le redémarrage complet du lab à 11 h 10, qui n'est pas une panne provoquée, et datait le trafic
  avec le retard d'un intervalle de collecte (3 minutes dans le modèle Zabbix). Les deux corrections suivent la façon dont
  les données sont collectées, pas les résultats. Pour comparaison, le premier passage donnait 7/12 pour le seuil, 10/12 pour IsolationForest et 8/12 pour Zabbix.
- **La contamination d'IsolationForest change le résultat** : de 7/12 à 0,05 jusqu'à 12/12 à 0,20, toujours sans fausse
  alerte (voir `resultats/resultats.md`). La valeur 0,15 était celle du script avant la campagne.
- **Le regroupement ne voit que les voisins directs.** Après une coupure du cœur, R5 (Antsiranana) signale une hausse du temps
  de ping 4 minutes plus tard : c'est la même panne (le trafic a été rerouté), mais R5 est à plusieurs sauts de R21. Elle reste donc un incident séparé.
- **Le rattachement d'un incident à une panne se fait par le temps seul.** Les alarmes « ping lent » de R20 sont
  une suite de la panne 3 (lien R17-R18 instable) mais arrivent 3 min 11 s après sa fin : elles sont comptées
  avec la panne 4. Le délai de Zabbix pour la panne 4 s'affiche donc à 0 s au lieu de 10 s.
- **Une alarme Zabbix est restée ouverte trop longtemps.** Le « Link down » de R21 ouvert à 11 h 56 ne s'est fermé
  qu'à 13 h 01, alors que le lien était rétabli à 12 h 01 ; la cause n'est pas élucidée. Pendant la panne 5, seul R25 a donc sonné.
- **Des routeurs émulés** : compteurs SNMP, horloges et temps de reconvergence d'eNSP ne sont pas ceux d'un vrai réseau.

## Reproduire

Prérequis : le lab de [huawei-ensp-ospf-labs](https://github.com/FreddyMahery/huawei-ensp-ospf-labs) (projet 2),
eNSP et VirtualBox sous Windows, une VM Debian 12 avec Zabbix 7.0 LTS.

1. Routeurs : appliquer [`configs/phase3-R21-R24-R17.txt`](configs/phase3-R21-R24-R17.txt) et
   [`configs/phase4-22-routeurs.txt`](configs/phase4-22-routeurs.txt), en remplaçant `<COMMUNAUTE>` par la communauté SNMP choisie.
2. VM : réseau ([`configs/vm-carte3-udptunnel.txt`](configs/vm-carte3-udptunnel.txt)) et rsyslog
   ([`configs/vm-rsyslog-ensp.conf`](configs/vm-rsyslog-ensp.conf) dans `/etc/rsyslog.d/`).
3. Zabbix : macro globale `{$SNMP_COMMUNITY}`, puis, dans la VM :

```bash
python3 -m venv ~/venv && ~/venv/bin/pip install -r requirements.txt
~/venv/bin/python scripts/creer_hotes_zabbix.py        # 25 hôtes, modèle Huawei VRP by SNMP, tags
~/venv/bin/python scripts/creer_carte_dashboard.py     # carte « Reseau national » et tableau de bord
~/venv/bin/python scripts/regler_intervalles.py        # trafic relevé toutes les minutes (facultatif)
```

4. Pannes : appliquer [`configs/phase5-telnet-pannes.txt`](configs/phase5-telnet-pannes.txt) sur R21, R17, R14 et R15, puis :

```bash
~/venv/bin/python scripts/provoquer_pannes.py test
~/venv/bin/python scripts/provoquer_pannes.py campagne --tours 3 --calme 8
```

5. Analyse :

```bash
sudo cp /var/log/ensp/routeurs.log data/syslog-routeurs.log && sudo chown $USER data/syslog-routeurs.log
~/venv/bin/python scripts/extraire_donnees.py
~/venv/bin/python scripts/analyser_pannes.py
```

Les mots de passe (Zabbix, telnet) sont demandés au clavier et ne sont jamais écrits dans un fichier.
L'analyse seule peut se relancer sans le lab, à partir des CSV de `data/` : `python scripts/analyser_pannes.py`.

## Versions

| Composant | Version utilisée | État en décembre 2026 |
| --- | --- | --- |
| Zabbix | 7.0 LTS (7.0.32) | Supporté jusqu'en juin 2027 (support limité jusqu'en juin 2029). La 8.0 LTS est sortie en novembre 2026 |
| Python | 3.11 dans la VM (Debian 12) | Scripts lancés en 3.11 ; analyse aussi exécutée en 3.13 ; compilation vérifiée de 3.11 à 3.13 |
| zabbix_utils | 2.0.5 | Dernière version |
| pandas, scikit-learn, matplotlib, numpy | analyse vérifiée avec 3.0, 1.10, 3.11 et 2.5 | À jour, sauf pandas : la 3.1 est sortie depuis, non testée ici. Minimums dans `requirements.txt` |
| telnetlib | bibliothèque standard jusqu'à Python 3.12 | Retirée en 3.13 : `requirements.txt` installe alors le paquet `standard-telnetlib` |

Les scripts suivent PEP 8 et PEP 257 (docstring de module avec usage et dépendances, docstrings de fonctions,
annotations de type) et passent `ruff` sans erreur.

## Contenu du dépôt

```
docs/        guides pas à pas avec schémas Mermaid et théorie
configs/     configurations routeurs (SNMP, syslog, telnet) et VM (réseau, rsyslog), sans secret
data/        routeurs.csv, liens.csv, pannes.csv (vérité terrain) et données extraites de la campagne
scripts/     création Zabbix, pannes, extraction, analyse
resultats/   tableaux, chronologie, détections par panne, incidents regroupés
captures/    9 captures Zabbix (configuration, carte, tableau de bord, campagne)
lab/         topologie eNSP avec le Cloud (les configurations des routeurs ne sont pas publiées)
outils/      scripts PowerShell de préparation du PC (diagnostic, mémoire, création de la VM)
```

La communauté SNMP, les mots de passe et le syslog brut (qui journalise les commandes tapées) ne sont pas publiés.

## Captures

Comment chaque capture a été obtenue : [guide 05](docs/05-captures-et-depannage.md).

| Les 25 routeurs dans Zabbix, avec leurs tags | Carte du réseau |
| --- | --- |
| ![Hôtes](captures/09-hotes-25-routeurs-tags.png) | ![Carte](captures/01-carte-reseau-national.png) |
| **Trafic du cœur pendant la campagne (3 pics)** | **Les 21 alarmes de la campagne (historique)** |
| ![Trafic](captures/05-trafic-campagne-3-pics.png) | ![Alarmes](captures/06-alarmes-campagne-historique.png) |
| **Phase 3 : premiers hôtes** | **Phase 3 : premières données SNMP** |
| ![Phase 3](captures/07-hotes-phase3-R17-R21-R24.png) | ![Données](captures/08-dernieres-donnees-R17-R21-R24.png) |
| **Tableau de bord, trafic du cœur** | **Redémarrage du lab avant la campagne** |
| ![Trafic du cœur](captures/03-dashboard-trafic-coeur.png) | ![Redémarrage](captures/04-alarmes-redemarrage-lab.png) |

---

Freddy Mahery Nomena · décembre 2026 · suite du projet [OSPF multi-area](https://github.com/FreddyMahery/huawei-ensp-ospf-labs)

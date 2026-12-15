# 04 · Détection et corrélation

## Objectif de l'étape

À partir des données de la campagne, répondre à trois questions :

1. Une règle simple et un modèle de machine learning retrouvent-ils les 12 pannes, et plus vite que Zabbix ?
2. Font-ils vraiment mieux que le hasard ?
3. Peut-on réduire le nombre d'alarmes à traiter en regroupant celles qui ont la même cause ?

```mermaid
flowchart TB
    subgraph EX["extraire_donnees.py (dans la VM)"]
        API["API Zabbix<br/>history.get, problem/event.get"] --> M[("mesures.csv")]
        API --> AL[("alarmes.csv")]
        SL["syslog brut<br/>(jamais publié)"] -->|"comptage par minute<br/>sans SHELL/CMDRECORD"| SM[("syslog_minute.csv")]
    end
    subgraph AN["analyser_pannes.py (n'importe où)"]
        M --> F["9 caractéristiques<br/>par minute"]
        SM --> F
        F --> S["Seuil<br/>moyenne + 3σ"]
        F --> IF["IsolationForest"]
        S --> EP["Minutes anormales<br/>→ détections"]
        IF --> EP
        EP --> EV["Évaluation<br/>contre pannes.csv"]
        EV --> CT["Contrôle<br/>contre le hasard"]
        AL --> RG["Regroupement<br/>union-find"]
        LI[("liens.csv")] --> RG
    end
    EV --> R[("resultats/")]
    CT --> R
    RG --> R
```

## Étape 1 : extraction

[`scripts/extraire_donnees.py`](../scripts/extraire_donnees.py) lit l'historique Zabbix par l'API : débit entrant
des interfaces physiques, état des interfaces, ping. Il lit aussi la liste des problèmes. Le syslog est réduit à
trois comptages par minute et par routeur : toutes les lignes, les lignes OSPF, les lignes d'interface.

Les lignes `SHELL/CMDRECORD` sont écartées pour deux raisons :

- elles contiennent les commandes du script de pannes, donc la **réponse** (ce serait de la triche) ;
- elles peuvent contenir des secrets.

## Étape 2 : caractéristiques par minute

| Caractéristique | Calcul | Panne qu'elle révèle |
| --- | --- | --- |
| `trafic_total` | Somme des débits entrants de toutes les interfaces | Pic de trafic |
| `trafic_max_lien` | Débit de l'interface la plus chargée | Pic concentré sur un chemin |
| `variation_trafic` | Écart absolu avec la minute précédente | Début ou fin brutale d'un flux |
| `interfaces_down` | Interfaces à l'état 2 (*down*) | Lien coupé, routeur isolé |
| `changements_etat` | Interfaces dont l'état a changé | Lien instable |
| `routeurs_injoignables` | Routeurs dont le ping vaut 0 | Routeur isolé |
| `syslog_lignes` | Lignes syslog reçues | Toute perturbation |
| `syslog_ospf` | Lignes OSPF (voisins perdus ou retrouvés) | Reconvergence |
| `syslog_interface` | Lignes d'interface (up, down) | Coupures, même de 20 s |

### Théorie : dater correctement un débit

Le débit Zabbix est une moyenne entre deux relevés espacés de 3 minutes, datée au **second** relevé
(voir [guide 02](02-snmp-syslog-zabbix.md)). Le dater à ce seul instant décale tout pic de trafic de 3 minutes.
Le script le reporte donc sur **toutes** les minutes de l'intervalle :

```mermaid
flowchart LR
    subgraph AVANT_C["Daté au relevé (faux)"]
        A1["12:06"] --- A2["12:07"] --- A3["12:08"] --- A4["12:09 : 230 kbit/s"]
    end
    subgraph APRES_C["Réparti sur l'intervalle (retenu)"]
        B1["12:07 : 230"] --- B2["12:08 : 230"] --- B3["12:09 : 230"]
    end
```

C'est une conséquence du **théorème d'échantillonnage** : un signal relevé toutes les *T* secondes ne peut pas
être daté plus finement que *T*. D'où la tolérance de 3 minutes de l'évaluation.

## Étape 3 : règle de seuil (référence)

Pour chaque caractéristique, on calcule la moyenne μ et l'écart-type σ des **60 minutes précédentes**. La minute
est anormale si une caractéristique dépasse μ + 3σ, c'est-à-dire un **score z** supérieur à 3.

```
z = (x − μ) / σ        anormale si z > 3
```

Pour une loi normale, z > 3 n'arrive que 0,13 % du temps. C'est la règle classique des tableaux de bord.

Sa faiblesse apparaît pendant la campagne : chaque panne gonfle σ pour l'heure qui suit. Le seuil monte, et la
panne suivante du même type peut passer dessous. Le 3ᵉ pic de trafic (13:48) est passé inaperçu de cette façon.

## Étape 4 : IsolationForest

**Principe.** Une anomalie est un point *facile à isoler*. L'algorithme construit des arbres en coupant au hasard :
il choisit une caractéristique, une valeur de coupe au hasard, et recommence dans chaque moitié.

```mermaid
flowchart TB
    T["Toutes les minutes"] -->|"syslog_interface < 7 ?"| G["oui : 170 minutes"]
    T -->|"non"| D["3 minutes<br/>isolées en 1 coupe<br/>→ anomalie"]
    G -->|"trafic_total < 410 kbit/s ?"| G2["oui : 160 minutes"]
    G -->|"non"| D2["10 minutes<br/>isolées en 2 coupes"]
    G2 -->|"… beaucoup d'autres coupes"| N["minute normale<br/>isolée en 9 coupes"]
```

Les valeurs de ce schéma sont des exemples pour l'explication. Une minute normale ressemble à beaucoup d'autres
et demande beaucoup de coupes. Une minute anormale est isolée très vite. Le score moyenne la profondeur
d'isolement *h(x)* sur 300 arbres :

```
s(x) = 2^( −E[h(x)] / c(n) )     proche de 1 : anomalie ; nettement sous 0,5 : normal
```

*c(n)* est la profondeur moyenne attendue pour *n* points ; elle sert à normaliser.

Réglages : 300 arbres, `random_state=42` (résultats reproductibles), caractéristiques centrées-réduites,
`contamination=0.15`, c'est-à-dire « environ 15 % des minutes sont anormales ». Le modèle est **non supervisé** :
il ne voit jamais `pannes.csv`. Il apprend sur toutes les minutes analysées, pannes comprises (option `--mode calme`
pour n'apprendre que sur la période calme).

## Étape 5 : évaluation

```mermaid
flowchart LR
    M["Minutes anormales"] -->|"écart ≤ 2 min"| D["Détections"]
    D --> Q{"Recouvre<br/>de début − 3 min à fin + 3 min<br/>d'une panne ?"}
    Q -->|"oui"| OK["Panne détectée<br/>délai = 1re minute anormale − début"]
    Q -->|"non"| FA["Fausse alerte"]
```

| Mesure | Définition |
| --- | --- |
| Rappel (pannes détectées) | Pannes recouvertes par au moins une détection, sur 12 |
| Fausses alertes | Détections pendant la campagne qui ne recouvrent aucune panne |
| Délai | Fin de la première minute anormale moins début de la panne, ramené à 0 s s'il est négatif |
| Précision à la minute | Part des minutes signalées qui tombent réellement dans une panne |

## Étape 6 : relecture critique et contrôle par le hasard

Avant publication, l'évaluation a été relue avec un œil critique. Un point fort ressort : **les pannes occupent
41 % des minutes de la campagne, et 88 % des minutes tombent dans une fenêtre de tolérance**. Avec 8 minutes de
calme entre deux pannes et 3 minutes de tolérance de chaque côté, il ne reste qu'environ 2 minutes « hors panne »
entre deux pannes. Compter les pannes touchées est donc un test **indulgent**.

Le contrôle ajouté à l'analyse tire 1 000 fois un détecteur qui signale des minutes **au hasard**, dans la même
proportion que la méthode testée, et l'évalue avec exactement les mêmes règles :

| Méthode | Pannes détectées | Fausses alertes | Au hasard (même part de minutes) | Probabilité de faire aussi bien au hasard | Précision à la minute (hasard : 41 %) |
| --- | --- | --- | --- | --- | --- |
| Seuil | 8 / 12 | 0 | 11,4 / 12 et 1,9 fausse alerte | 9,1 % | 79 % |
| IsolationForest | 11 / 12 | 0 | 10,0 / 12 et 1,7 fausse alerte | 6,2 % | **86 %** |

Lecture :

- **Le décompte « 11 / 12 » seul ne prouve pas grand-chose.** Un détecteur au hasard en trouve 10 en moyenne.
  Ce qui distingue les méthodes, c'est l'**absence de fausse alerte** et surtout la **précision à la minute** :
  86 % des minutes signalées par IsolationForest sont dans une panne, contre 41 % pour le hasard. C'est le
  résultat solide du projet.
- La règle de seuil signale plus de minutes (38) mais rate 4 pannes entières. Elle est assez précise quand elle
  sonne (79 %), mais elle concentre ses minutes sur les pannes les plus visibles. Au simple décompte, elle fait même
  moins bien que le hasard.
- **Avec une tolérance plus stricte** (rien avant le début de la panne), IsolationForest passe à 10 / 12 avec
  2 fausses alertes ; la règle de seuil reste à 8 / 12 sans fausse alerte. Le résultat dépend donc du protocole,
  et le README le dit.
- **Les délais de 0 s ne sont pas des détections instantanées.** Un débit réparti sur son intervalle de 3 minutes
  peut marquer les minutes qui précèdent le début de la panne ; le délai est alors ramené à 0. Pour le trafic, le
  délai réel n'est connu qu'à 3 minutes près.

Pour un vrai test, la suite logique serait une campagne plus longue, avec des pannes **rares** et espacées de
façon irrégulière (par exemple 12 pannes sur 24 heures). Une part de minutes en panne proche de 1 %, comme en
exploitation réelle, rendrait le décompte des fausses alertes beaucoup plus exigeant.

## Étape 7 : regroupement des alarmes

**Problème d'exploitation.** Une seule cause produit plusieurs alarmes. R13 isolé donne « Link down » sur R14,
« Link down » sur R15 puis « R13 injoignable ». Un opérateur ne devrait traiter qu'un seul **incident**.

**Règle.** Deux alarmes sont liées si elles naissent à moins de 2 minutes d'intervalle **et** sur le même routeur
ou sur deux routeurs voisins (`data/liens.csv`). Un incident est un groupe d'alarmes reliées de proche en proche.

```mermaid
flowchart LR
    A1["12:32:52<br/>R14 Link down"] ---|"voisins, 2 s"| A2["12:32:54<br/>R15 Link down"]
    A1 ---|"voisins R14-R13, 116 s"| A3["12:34:48<br/>R13 injoignable"]
    A2 ---|"voisins R15-R13, 114 s"| A3
    A3 --> INC["1 incident<br/>3 alarmes"]
```

**Théorie : union-find.** Chaque alarme commence seule dans son groupe. Chaque fois que deux alarmes sont liées,
on fusionne leurs groupes (`parent[racine(j)] = racine(i)`). La compression de chemin rend chaque recherche quasi
constante. C'est l'algorithme des **composantes connexes** d'un graphe, utilisé ici comme corrélation topologique.

Résultat : 21 alarmes deviennent **12 incidents** (−43 %), soit 1,5 incident par panne détectée au lieu de 2,5 alarmes.

Limites constatées :

- **Voisins directs seulement.** R5 (ping lent, 4 minutes après une coupure du cœur) est à plusieurs sauts de R21 :
  il reste un incident séparé. Une corrélation par chemin (les routeurs dont le chemin depuis la VM traverse le lien
  coupé) le rattacherait.
- **Rattachement à une panne par le temps seul.** Les alarmes R20 (12:27 et 12:29) sont une conséquence de la panne 3
  (lien R17-R18 instable, R20 est derrière R18), mais elles arrivent 3 min 11 s après sa fin. L'incident est donc
  rattaché à la panne 4, dont la fenêtre de tolérance commence à 12:29:42. Cela ne change pas le nombre de pannes
  détectées par Zabbix (R14 et R15 sonnent à 12:32:52 et 12:32:54), mais son délai pour la panne 4 est affiché à 0 s au lieu de 10 s.

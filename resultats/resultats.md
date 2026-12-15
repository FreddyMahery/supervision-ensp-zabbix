# Resultats sur les pannes provoquees

12 pannes provoquees (lien_coeur x3, pic_trafic x3, lien_instable x3, routeur_isole x3).

## Detection

| Methode | Pannes detectees | Fausses alertes | Delai moyen de detection |
| --- | --- | --- | --- |
| Seuil (moyenne + 3 sigma) | 8 / 12 | 0 | 26 s |
| IsolationForest (contamination 0.15) | 11 / 12 | 0 | 42 s |
| Alarmes Zabbix brutes | 8 / 12 | 0 | 24 s |

Detail par scenario (pannes detectees) :

| Scenario | Seuil (moyenne + 3 sigma) | IsolationForest (contamination 0.15) | Alarmes Zabbix brutes |
| --- | --- | --- | --- |
| lien_coeur | 2 / 3 | 2 / 3 | 3 / 3 |
| pic_trafic | 2 / 3 | 3 / 3 | 0 / 3 |
| lien_instable | 1 / 3 | 3 / 3 | 2 / 3 |
| routeur_isole | 3 / 3 | 3 / 3 | 3 / 3 |

Sensibilite d'IsolationForest au parametre de contamination (mode tout) :

| Contamination | Pannes detectees | Fausses alertes | Delai moyen |
| --- | --- | --- | --- |
| 0.05 | 7 / 12 | 0 | 81 s |
| 0.10 | 9 / 12 | 0 | 74 s |
| 0.15 | 11 / 12 | 0 | 42 s |
| 0.20 | 12 / 12 | 0 | 45 s |

## Regroupement des alarmes

| | Avant regroupement | Apres regroupement |
| --- | --- | --- |
| Alarmes / incidents | 21 alarmes | 12 incidents |
| Lies a une panne | 20 alarmes | 12 incidents |
| Moyenne par panne detectee | 2.5 alarmes | 1.5 incidents |
| Bruit (hors panne) | 1 alarmes | 0 incidents |

Reduction du nombre d'elements a traiter : 43 %.

## Controle : mieux que le hasard ?

Pendant la campagne, 41 % des minutes sont en panne et 88 % tombent dans une fenetre de tolerance (3 min avant, 3 min apres).
Un detecteur au hasard qui signale la meme part de minutes est evalue avec les memes regles (1000 tirages).

| Methode | Minutes signalees | Dont en panne (precision) | Hasard : pannes detectees | Hasard : fausses alertes | Probabilite de faire aussi bien au hasard |
| --- | --- | --- | --- | --- | --- |
| Seuil (moyenne + 3 sigma) | 38 | 79 % (hasard : 41 %) | 11.4 / 12 | 1.9 | 9.1 % |
| IsolationForest (contamination 0.15) | 28 | 86 % (hasard : 41 %) | 10.0 / 12 | 1.7 | 6.2 % |

Decompte selon la tolerance (avant / apres la panne, en secondes) :

| Methode | Avant | Apres | Pannes detectees | Fausses alertes |
| --- | --- | --- | --- | --- |
| Seuil (moyenne + 3 sigma) | 180 | 180 | 8 / 12 | 0 |
| Seuil (moyenne + 3 sigma) | 0 | 180 | 8 / 12 | 0 |
| Seuil (moyenne + 3 sigma) | 0 | 60 | 8 / 12 | 0 |
| IsolationForest (contamination 0.15) | 180 | 180 | 11 / 12 | 0 |
| IsolationForest (contamination 0.15) | 0 | 180 | 10 / 12 | 2 |
| IsolationForest (contamination 0.15) | 0 | 60 | 10 / 12 | 2 |

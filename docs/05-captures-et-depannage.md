# 05 · Captures et dépannage

## Comment les captures ont été obtenues

Toutes les captures viennent de l'interface web Zabbix (`http://192.168.56.10/zabbix`, navigateur Windows).
Une capture n'a pas besoin d'être prise pendant la panne : Zabbix garde l'historique, il suffit de choisir la
bonne période.

```mermaid
flowchart LR
    Q{"Que montrer ?"} -->|"la topologie"| C1["Monitoring → Maps"]
    Q -->|"une vue d'ensemble"| C2["Dashboards"]
    Q -->|"des courbes passées"| C3["Dashboard ou Latest data → Graph<br/>+ sélecteur de période"]
    Q -->|"des alarmes passées"| C4["Monitoring → Problems<br/>Show : History + période"]
    Q -->|"la configuration"| C5["Data collection → Hosts"]
```

| Capture | Écran Zabbix | Réglage utile | Ce qu'elle prouve |
| --- | --- | --- | --- |
| [01](../captures/01-carte-reseau-national.png) carte du réseau | Monitoring → Maps → « Reseau national » | Carte créée par script | 25 routeurs et 30 liens, état en couleur |
| [02](../captures/02-dashboard-reseau-national.png) tableau de bord | Dashboards → « Reseau national » | | Vue d'exploitation : problèmes, disponibilité, carte |
| [03](../captures/03-dashboard-trafic-coeur.png) trafic du cœur | Même tableau de bord, graphe | Période : dernière heure | Collecte des débits sur les liens du cœur |
| [04](../captures/04-alarmes-redemarrage-lab.png) redémarrage du lab | Tableau de bord, « Problemes en cours » | | Les alarmes « restarted » après le redémarrage de 11 h 10, résolues |
| [05](../captures/05-trafic-campagne-3-pics.png) trafic pendant la campagne | Graphe du tableau de bord | Période : 11:50 → 14:30 | Les 3 pics de trafic vers R16 |
| [06](../captures/06-alarmes-campagne-historique.png) alarmes de la campagne | Monitoring → Problems | **Show : History**, période 11:50 → 14:30 | Les 21 alarmes de la campagne, avec leur durée |
| [07](../captures/07-hotes-phase3-R17-R21-R24.png) premiers hôtes | Data collection → Hosts | | Phase 3 : R17, R21, R24 avec SNMP vert |
| [08](../captures/08-dernieres-donnees-R17-R21-R24.png) premières données | Monitoring → Latest data | Filtre sur les 3 hôtes | Les valeurs SNMP arrivent (état, débits, ping) |
| [09](../captures/09-hotes-25-routeurs-tags.png) 25 hôtes | Data collection → Hosts | | Les 25 routeurs, SNMP vert, tags `region`, `zone`, `role` |

> **Piège rencontré.** Le premier essai de la capture 06 était en mode *Recent problems* : Zabbix n'y affiche que
> les problèmes encore ouverts ou fermés depuis peu. Pour voir une campagne terminée, il faut **Show : History**.

Les captures sont recadrées sur Zabbix, sans la barre du navigateur. Avant de publier une capture, vérifier qu'elle ne montre ni mot de passe, ni communauté SNMP (champ des macros,
détail d'une interface SNMP), ni adresse personnelle.

## Où taper quoi

Trois « endroits » se ressemblent et se confondent facilement :

```mermaid
flowchart LR
    PS["PowerShell (Windows)<br/>invite PS C:"] -->|"ssh freddy@192.168.56.10"| SSH["Session SSH dans la VM<br/>invite : freddy@supervision:~$"]
    SSH -->|"tmux new -s campagne"| TM["tmux dans la VM<br/>barre verte en bas"]
    TM -->|"Ctrl+B puis D (détacher)"| SSH
    SSH -->|"tmux attach -t campagne"| TM
    SSH -->|"exit"| PS
```

| Je veux… | Où | Commande |
| --- | --- | --- |
| Copier un fichier de la VM vers Windows | PowerShell (pas dans la VM) | `scp freddy@192.168.56.10:~/supervision-ensp-zabbix/data/pannes.csv D:\…\data\` |
| Lancer une longue campagne sans risque | tmux dans la VM | `tmux new -s campagne`, puis la commande |
| Retrouver une campagne en cours | SSH dans la VM | `tmux attach -t campagne` |
| Configurer un routeur | Console du routeur dans eNSP | Coller le bloc de `configs/` |

`tmux` garde le programme en vie si la fenêtre SSH se ferme. Sans lui, fermer PowerShell arrête la campagne.

## Journal de dépannage

| Problème | Symptôme | Cause | Solution |
| --- | --- | --- | --- |
| Hyper-V et VirtualBox | Le diagnostic du PC signale l'intégrité de la mémoire active | Hyper-V chargé : VirtualBox tourne alors en mode dégradé | Désactiver l'intégrité de la mémoire dans Sécurité Windows, redémarrer |
| Installation Zabbix | Erreur de langue dans l'assistant web | Locales absentes dans Debian | Générer `en_US.UTF-8` et `fr_FR.UTF-8` (`dpkg-reconfigure locales`) |
| eNSP plante | « Manque de mémoire » avec 25 routeurs | Mémoire engagée au maximum (fichier d'échange de 8 Go) | Fichier d'échange 16 à 24 Go, VM à 2 Go sans fenêtre, ne démarrer que les routeurs |
| Pont eNSP ↔ VM | Aucun ping entre la VM et R21 | Plugin Cloud 32 bits incompatible avec WinPcap et Npcap sous Windows 11 | Tunnel UDP VirtualBox ↔ Cloud (guide 01) |
| Script de carte | `FileNotFoundError: ../data/liens.csv` | Script lancé depuis un autre dossier | Chemins calculés depuis l'emplacement du script |
| Telnet | Identifiant refusé | Fins de ligne `\n` au lieu de `\r\n` | `\r\n` dans le script |
| Telnet | `system-view` : « Unrecognized command » | Session ouverte au niveau 0 | `user privilege level 15` sous `user-interface vty 0 4` |
| Campagne | `tmux ls` : *no server running* | Les lignes collées ont lancé la campagne dans la fenêtre SSH | Sans gravité ici : la fenêtre est restée ouverte et les 12 pannes ont été jouées |
| Copie des résultats | `ssh: Could not resolve hostname d` | `scp` tapé **dans** la VM, qui ne connaît pas `D:` | Taper `exit`, vérifier l'invite `PS C:\>`, relancer `scp` |
| Analyse, 1er passage | Fausses alertes à 11 h 10, pics datés 3 min trop tard | Redémarrage du lab inclus ; débit daté au second relevé | Analyse à partir de 30 min avant la 1re panne ; débit réparti sur l'intervalle |
| pandas 3 | Horodatages faux d'un facteur 1 000 | `astype("int64")` dépend de la résolution interne (ns ou µs) | Conversion explicite en secondes (`// pd.Timedelta(seconds=1)`) |

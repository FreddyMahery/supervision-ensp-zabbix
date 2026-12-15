#!/usr/bin/env python3
"""Extrait de Zabbix et du syslog les données de la campagne de pannes, vers ``data/``.

Fichiers produits, sans aucun secret, donc publiables :

``data/mesures.csv``
    ``horodatage, routeur, interface, mesure, valeur``, avec ``mesure`` parmi
    ``bits_in`` / ``bits_out`` (débit en bit/s), ``statut`` (``ifOperStatus`` :
    1 = up, 2 = down) et ``ping`` (1 = répond, 0 = échec).
    Seules les interfaces physiques (``Ethernet`` et ``GigabitEthernet``) sont gardées.
``data/alarmes.csv``
    ``eventid, debut, fin, routeur, severite, nom`` : les problèmes Zabbix
    (événements de déclencheurs) des routeurs, avec leur heure de résolution.
``data/syslog_minute.csv``
    ``minute, routeur, lignes, lignes_ospf, lignes_interface`` : nombre de lignes
    syslog par minute et par routeur. Les lignes ``SHELL``, ``CMDRECORD``, ``VTY``,
    ``LOGIN`` et ``LOGOUT`` sont écartées : ce sont les traces des commandes telnet
    du script de pannes, elles trahiraient la vérité terrain (et peuvent contenir
    des secrets tapés à la console).

Période par défaut : de 60 minutes avant la première panne de ``data/pannes.csv``
jusqu'à 15 minutes après la dernière.

Usage (dans la VM)::

    sudo cp /var/log/ensp/routeurs.log data/syslog-routeurs.log && sudo chown $USER data/syslog-routeurs.log
    ~/venv/bin/python scripts/extraire_donnees.py

Le syslog brut copié dans ``data/`` est exclu du dépôt par ``.gitignore`` (``*.log``).

Dépendances : Python >= 3.11, zabbix_utils >= 2.0 (testé avec 2.0.5 et Zabbix 7.0.32 LTS).
"""

import argparse
import csv
import getpass
import os
import re
from collections import defaultdict
from collections.abc import Iterator
from datetime import datetime, timedelta

from zabbix_utils import ZabbixAPI

__version__ = "1.0.1"

DOSSIER_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
GROUPE = "Routeurs eNSP"
RE_IFACE = re.compile(r"Interface (\S+?)\(")             # « Interface Ethernet0/0/1(): ... »
RE_PHYS = re.compile(r"^(GigabitEthernet|Ethernet)\d")    # interfaces physiques uniquement
EXCLUS = ("SHELL", "CMDRECORD", "VTY", "LOGIN", "LOGOUT")  # traces des sessions telnet


def chemin(nom: str) -> str:
    """Renvoie le chemin d'un fichier du dossier ``data/``."""
    return os.path.join(DOSSIER_DATA, nom)


def periode_par_defaut() -> tuple[datetime, datetime]:
    """Calcule la période à extraire à partir de ``data/pannes.csv``.

    Returns:
        Le couple (début, fin) : 60 min avant la première panne, 15 min après la dernière.

    Raises:
        SystemExit: Si ``pannes.csv`` est vide.
    """
    with open(chemin("pannes.csv"), newline="", encoding="utf-8") as f:
        lignes = list(csv.DictReader(f))
    if not lignes:
        raise SystemExit("data/pannes.csv est vide : lance d'abord provoquer_pannes.py")
    debut = min(datetime.fromisoformat(x["debut"]) for x in lignes) - timedelta(minutes=60)
    fin = max(datetime.fromisoformat(x["fin"]) for x in lignes) + timedelta(minutes=15)
    return debut, fin


def par_paquets(liste: list, n: int = 200) -> Iterator[list]:
    """Découpe une liste en paquets de ``n`` éléments (limite la taille des requêtes API)."""
    for i in range(0, len(liste), n):
        yield liste[i:i + n]


def extraire_zabbix(api: ZabbixAPI, t0: int, t1: int) -> None:
    """Écrit ``mesures.csv`` et ``alarmes.csv`` pour la période ``[t0, t1]``.

    Args:
        api: Session Zabbix ouverte.
        t0: Début de la période, en secondes Unix.
        t1: Fin de la période, en secondes Unix.
    """
    gid = api.hostgroup.get(filter={"name": [GROUPE]}, output=["groupid"])[0]["groupid"]
    hotes = {h["hostid"]: h["host"] for h in api.host.get(groupids=[gid], output=["hostid", "host"])}
    print(f"{len(hotes)} routeurs")

    # Éléments à extraire : itemid -> (routeur, interface, mesure, type de valeur).
    items = {}
    for prefixe, mesure in (("net.if.in[", "bits_in"), ("net.if.out[", "bits_out"),
                            ("net.if.status[", "statut")):
        for it in api.item.get(hostids=list(hotes), search={"key_": prefixe}, startSearch=True,
                               output=["itemid", "hostid", "name", "value_type"]):
            m = RE_IFACE.search(it["name"])
            if m and RE_PHYS.match(m.group(1)):
                items[it["itemid"]] = (hotes[it["hostid"]], m.group(1), mesure, it["value_type"])
    for it in api.item.get(hostids=list(hotes), filter={"key_": "icmpping"},
                           output=["itemid", "hostid", "value_type"]):
        items[it["itemid"]] = (hotes[it["hostid"]], "", "ping", it["value_type"])
    print(f"{len(items)} elements (interfaces physiques + ping)")

    # history.get exige un seul type de valeur par appel : on regroupe par type.
    par_type = defaultdict(list)
    for iid, (_, _, _, vt) in items.items():
        par_type[int(vt)].append(iid)
    n = 0
    with open(chemin("mesures.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["horodatage", "routeur", "interface", "mesure", "valeur"])
        for vt, ids in par_type.items():
            for paquet in par_paquets(ids):
                for h in api.history.get(history=vt, itemids=paquet, time_from=t0, time_till=t1,
                                         output=["itemid", "clock", "value"], sortfield="clock"):
                    r, iface, mesure, _ = items[h["itemid"]]
                    w.writerow([h["clock"], r, iface, mesure, h["value"]])
                    n += 1
    print(f"data/mesures.csv : {n} valeurs")

    # Problèmes : événements de déclencheur (source 0, objet 0) passés à l'état PROBLEM (value 1).
    evts = api.event.get(source=0, object=0, value=1, groupids=[gid], time_from=t0, time_till=t1,
                         output=["eventid", "clock", "name", "severity", "r_eventid"],
                         selectHosts=["host"], sortfield=["clock"])
    rids = [e["r_eventid"] for e in evts if e["r_eventid"] != "0"]
    fins = {}
    for paquet in par_paquets(rids):
        fins.update({e["eventid"]: e["clock"] for e in api.event.get(eventids=paquet, output=["eventid", "clock"])})
    with open(chemin("alarmes.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["eventid", "debut", "fin", "routeur", "severite", "nom"])
        for e in evts:
            routeur = e["hosts"][0]["host"] if e.get("hosts") else ""
            w.writerow([e["eventid"], e["clock"], fins.get(e["r_eventid"], ""), routeur, e["severity"], e["name"]])
    print(f"data/alarmes.csv : {len(evts)} alarmes")


def extraire_syslog(fichier: str, t0: float, t1: float) -> None:
    """Résume le syslog des routeurs en comptages par minute dans ``syslog_minute.csv``.

    Chaque ligne du fichier a le format du gabarit rsyslog du projet :
    ``<heure de réception RFC 3339> <IP source> <étiquette><message>``.

    Args:
        fichier: Copie du journal ``/var/log/ensp/routeurs.log``.
        t0: Début de la période, en secondes Unix.
        t1: Fin de la période, en secondes Unix.
    """
    if not os.path.exists(fichier):
        print(f"(syslog ignore : {fichier} absent, voir l'usage en tete du script)")
        return
    ip_routeur = {}
    with open(chemin("routeurs.csv"), newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            ip_routeur[r["ip_supervision"]] = r["nom"]
    ip_routeur["10.99.0.2"] = "R21"  # adresse de R21 côté VM, si la source n'est pas la loopback
    compte = defaultdict(lambda: [0, 0, 0])
    with open(fichier, encoding="utf-8", errors="ignore") as f:
        for ligne in f:
            morceaux = ligne.split(" ", 2)
            if len(morceaux) < 3:
                continue
            try:
                t = datetime.fromisoformat(morceaux[0]).timestamp()
            except ValueError:
                continue
            if not t0 <= t <= t1:
                continue
            texte = morceaux[2]
            if any(x in texte for x in EXCLUS):
                continue
            cle = (int(t // 60 * 60), ip_routeur.get(morceaux[1], morceaux[1]))
            compte[cle][0] += 1
            if "OSPF" in texte:
                compte[cle][1] += 1
            if "IFNET" in texte or "IFPDT" in texte or "PHY" in texte or "LINK" in texte.upper():
                compte[cle][2] += 1
    with open(chemin("syslog_minute.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["minute", "routeur", "lignes", "lignes_ospf", "lignes_interface"])
        for (m, r), (a, b, c) in sorted(compte.items()):
            w.writerow([m, r, a, b, c])
    print(f"data/syslog_minute.csv : {len(compte)} couples minute/routeur")


def main() -> None:
    """Détermine la période, puis extrait les données de Zabbix et du syslog."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--url", default="http://localhost/zabbix")
    p.add_argument("--user", default="Admin")
    p.add_argument("--debut", help="ISO 8601, ex. 2026-12-14T11:00:00+03:00")
    p.add_argument("--fin", help="ISO 8601")
    p.add_argument("--syslog", default=chemin("syslog-routeurs.log"))
    a = p.parse_args()
    d, f = periode_par_defaut() if not (a.debut and a.fin) else (None, None)
    debut = datetime.fromisoformat(a.debut) if a.debut else d
    fin = datetime.fromisoformat(a.fin) if a.fin else f
    t0, t1 = int(debut.timestamp()), int(fin.timestamp())
    print(f"Periode : {debut.astimezone():%Y-%m-%d %H:%M} -> {fin.astimezone():%H:%M}")

    api = ZabbixAPI(url=a.url)
    api.login(user=a.user, password=getpass.getpass(f"Mot de passe Zabbix ({a.user}) : "))
    extraire_zabbix(api, t0, t1)
    api.logout()
    extraire_syslog(a.syslog, t0, t1)


if __name__ == "__main__":
    main()

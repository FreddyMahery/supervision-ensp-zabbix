#!/usr/bin/env python3
"""Crée la carte « Reseau national » (25 routeurs, 30 liens) et le tableau de bord du même nom.

* **Carte** : une icône par routeur, placée par région autour de l'anneau du cœur
  (Antananarivo), et un trait par lien de ``data/liens.csv``. Les liens du cœur
  (réseaux ``1.1.x.0/24``) sont en bleu et en gras. Une icône signale le problème
  en cours de son routeur.
* **Tableau de bord** : la carte, les problèmes en cours, la disponibilité des
  hôtes et un graphique du trafic reçu par les routeurs du cœur.

Le script est relançable : si la carte ou le tableau de bord existent déjà, ils
sont supprimés puis recréés.

Usage (dans la VM)::

    ~/venv/bin/python scripts/creer_carte_dashboard.py

Dépendances : Python >= 3.11, zabbix_utils >= 2.0 (testé avec 2.0.5 et Zabbix 7.0.32 LTS).
"""

import argparse
import csv
import getpass
import os

from zabbix_utils import ZabbixAPI

__version__ = "1.1.0"

DOSSIER_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
NOM = "Reseau national"
GROUPE = "Routeurs eNSP"

#: Position (x, y) de chaque routeur sur une carte de 1400 x 950 pixels :
#: le cœur au centre, chaque région dans sa direction géographique.
POS = {
    # Cœur Antananarivo (anneau, area 0)
    "R21": (620, 380), "R25": (760, 330), "R22": (840, 450), "R24": (740, 560), "R23": (590, 520),
    # Mahajanga (area 1), nord-ouest
    "R4": (420, 300), "R2": (300, 170), "R3": (260, 320), "R1": (140, 220),
    # Antsiranana (area 2), nord-est
    "R7": (880, 200), "R8": (980, 90), "R6": (1060, 220), "R5": (1150, 100),
    # Toamasina (area 3), est
    "R11": (1020, 470), "R9": (1150, 390), "R12": (1150, 560), "R10": (1290, 470),
    # Fianarantsoa (area 4), sud
    "R17": (820, 690), "R18": (960, 760), "R19": (700, 790), "R20": (850, 860),
    # Toliara (area 5), sud-ouest
    "R14": (430, 640), "R13": (300, 580), "R16": (380, 800), "R15": (200, 730),
}


def creer_carte(api: ZabbixAPI, hotes: dict[str, str], fichier_liens: str) -> str:
    """Supprime puis recrée la carte réseau.

    Args:
        api: Session Zabbix ouverte.
        hotes: Identifiant Zabbix de chaque routeur, par nom (``{"R1": "10601", ...}``).
        fichier_liens: Chemin de ``liens.csv`` (colonnes ``routeur_a``, ``routeur_b``, ``reseau``).

    Returns:
        L'identifiant (``sysmapid``) de la carte créée.
    """
    icones = api.image.get(output=["imageid", "name"], filter={"imagetype": 1})
    par_nom = {i["name"]: i["imageid"] for i in icones}
    icone = par_nom.get("Router_(64)") or par_nom.get("Router_(48)") or icones[0]["imageid"]

    for m in api.map.get(output=["sysmapid"], filter={"name": NOM}):
        api.map.delete(m["sysmapid"])

    # Identifiants locaux des éléments de la carte, utilisés par les liens.
    ids = {nom: str(i + 1) for i, nom in enumerate(sorted(POS, key=lambda n: int(n[1:])))}
    selements = [{
        "selementid": ids[nom], "elementtype": 0, "elements": [{"hostid": hotes[nom]}],
        "iconid_off": icone, "x": POS[nom][0], "y": POS[nom][1], "label": "{HOST.NAME}",
    } for nom in POS]
    links = []
    with open(fichier_liens, newline="", encoding="utf-8") as f:
        for lien in csv.DictReader(f):
            coeur = lien["reseau"].startswith("1.1.")
            links.append({"selementid1": ids[lien["routeur_a"]], "selementid2": ids[lien["routeur_b"]],
                          "color": "1F65F4" if coeur else "7A7A7A", "drawtype": 2 if coeur else 0,
                          "label": lien["reseau"]})
    smap = api.map.create(name=NOM, width=1400, height=950, label_type=0, expandproblem=1,
                          highlight=1, selements=selements, links=links)
    print(f"Carte creee : {NOM} ({len(selements)} routeurs, {len(links)} liens)")
    return smap["sysmapids"][0]


def creer_tableau_de_bord(api: ZabbixAPI, mapid: str) -> str:
    """Supprime puis recrée le tableau de bord (carte, problèmes, disponibilité).

    La grille d'un tableau de bord Zabbix 7.0 fait 72 colonnes de large.

    Args:
        api: Session Zabbix ouverte.
        mapid: Identifiant de la carte à afficher.

    Returns:
        L'identifiant (``dashboardid``) du tableau de bord créé.
    """
    gid = api.hostgroup.get(filter={"name": [GROUPE]}, output=["groupid"])[0]["groupid"]
    for d in api.dashboard.get(output=["dashboardid"], filter={"name": NOM}):
        api.dashboard.delete(d["dashboardid"])
    # Types de champ des widgets : 8 = carte, 2 = groupe d'hôtes.
    widgets = [
        {"type": "map", "name": "Carte du reseau national", "x": 0, "y": 0, "width": 44, "height": 12,
         "fields": [{"type": 8, "name": "sysmapid", "value": mapid}]},
        {"type": "problems", "name": "Problemes en cours", "x": 44, "y": 0, "width": 28, "height": 8,
         "fields": [{"type": 2, "name": "groupids", "value": gid}]},
        {"type": "hostavail", "name": "Disponibilite des routeurs", "x": 44, "y": 8, "width": 28, "height": 4,
         "fields": [{"type": 2, "name": "groupids", "value": gid}]},
    ]
    dash = api.dashboard.create(name=NOM, display_period=30, auto_start=1, pages=[{"widgets": widgets}])
    print(f"Tableau de bord cree : {NOM}")
    return dash["dashboardids"][0]


def ajouter_graphe_coeur(api: ZabbixAPI, dashboardid: str) -> None:
    """Ajoute le graphique du trafic reçu par les routeurs du cœur (R21 à R25).

    Le format des champs du widget ``svggraph`` change d'une version de Zabbix à
    l'autre : l'ajout est donc tenté séparément, et un échec n'arrête pas le script.

    Args:
        api: Session Zabbix ouverte.
        dashboardid: Identifiant du tableau de bord à compléter.
    """
    graphe = {"type": "svggraph", "name": "Trafic des liens du coeur (bits/s)", "x": 0, "y": 12,
              "width": 72, "height": 6, "fields": [
                  *[{"type": 1, "name": f"ds.0.hosts.{i}", "value": f"R2{i + 1}"} for i in range(5)],
                  {"type": 1, "name": "ds.0.items.0", "value": "Interface *Ethernet0/0/*: Bits received"},
                  {"type": 1, "name": "ds.0.color", "value": "1F65F4"},
                  {"type": 0, "name": "ds.0.aggregate_function", "value": 0},
              ]}
    try:
        page = api.dashboard.get(dashboardids=[dashboardid], selectPages="extend")[0]["pages"][0]
        page["widgets"].append(graphe)
        api.dashboard.update(dashboardid=dashboardid,
                             pages=[{"dashboard_pageid": page["dashboard_pageid"], "widgets": page["widgets"]}])
        print("Graphique du trafic du coeur ajoute.")
    except Exception as e:  # noqa: BLE001 - toute erreur d'API est seulement signalée
        print(f"Graphique non ajoute automatiquement ({e}). Ajoute-le a la main dans le tableau de bord.")


def main() -> None:
    """Vérifie que les 25 hôtes existent, puis crée la carte et le tableau de bord."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--csv-liens", default=os.path.join(DOSSIER_DATA, "liens.csv"))
    p.add_argument("--url", default="http://localhost/zabbix")
    p.add_argument("--user", default="Admin")
    a = p.parse_args()

    api = ZabbixAPI(url=a.url)
    api.login(user=a.user, password=getpass.getpass(f"Mot de passe Zabbix ({a.user}) : "))

    hotes = {h["host"]: h["hostid"] for h in api.host.get(output=["host"], filter={"host": list(POS)})}
    manquants = sorted(set(POS) - set(hotes))
    if manquants:
        raise SystemExit(f"Hotes absents de Zabbix : {manquants}")

    mapid = creer_carte(api, hotes, a.csv_liens)
    did = creer_tableau_de_bord(api, mapid)
    ajouter_graphe_coeur(api, did)
    api.logout()
    print(f"\nOuvre : Dashboards -> {NOM}")


if __name__ == "__main__":
    main()

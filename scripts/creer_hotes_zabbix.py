#!/usr/bin/env python3
"""Crée ou complète dans Zabbix un hôte par routeur eNSP, à partir de ``data/routeurs.csv``.

Pour chaque ligne du CSV, le script :

* crée l'hôte s'il n'existe pas, dans le groupe ``Routeurs eNSP``, lié au modèle
  officiel ``Huawei VRP by SNMP`` (qui contient déjà le ping ICMP), avec une
  interface SNMPv2c sur la loopback de supervision ``1.255.0.X``, port 161 ;
* sinon, met seulement à jour ses tags ``region``, ``zone`` et ``role``, qui
  servent ensuite à filtrer les problèmes et à regrouper les alarmes.

La communauté SNMP n'apparaît jamais ici : l'interface utilise la macro globale
``{$SNMP_COMMUNITY}``, définie une fois dans *Administration > Macros*.

Usage (dans la VM)::

    ~/venv/bin/python scripts/creer_hotes_zabbix.py --dry-run   # affiche sans rien changer
    ~/venv/bin/python scripts/creer_hotes_zabbix.py

Le mot de passe du compte Zabbix est demandé au clavier et n'est jamais écrit.

Dépendances : Python >= 3.11, zabbix_utils >= 2.0 (testé avec 2.0.5 et Zabbix 7.0.32 LTS).
"""

import argparse
import csv
import getpass
import os

from zabbix_utils import ZabbixAPI

__version__ = "1.1.0"

DOSSIER_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
GROUPE = "Routeurs eNSP"
MODELE = "Huawei VRP by SNMP"


def interface_snmp(ip: str) -> dict:
    """Construit l'interface SNMPv2c d'un hôte Zabbix.

    Args:
        ip: Adresse de la loopback de supervision du routeur (ex. ``1.255.0.21``).

    Returns:
        Le dictionnaire attendu par ``host.create`` : type 2 (SNMP), version 2c,
        requêtes groupées (``bulk``) et communauté lue dans la macro globale.
    """
    return {
        "type": 2, "main": 1, "useip": 1, "ip": ip, "dns": "", "port": "161",
        "details": {"version": 2, "bulk": 1, "community": "{$SNMP_COMMUNITY}"},
    }


def tags_routeur(ligne: dict) -> list[dict]:
    """Traduit une ligne de ``routeurs.csv`` en tags Zabbix.

    Args:
        ligne: Ligne du CSV (colonnes ``region``, ``zone_ospf`` et ``role``).

    Returns:
        La liste des tags ``region``, ``zone`` et ``role`` de l'hôte.
    """
    return [{"tag": "region", "value": ligne["region"]},
            {"tag": "zone", "value": ligne["zone_ospf"]},
            {"tag": "role", "value": ligne["role"]}]


def main() -> None:
    """Lit le CSV, puis crée ou met à jour les hôtes dans Zabbix."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--csv", default=os.path.join(DOSSIER_DATA, "routeurs.csv"))
    p.add_argument("--url", default="http://localhost/zabbix")
    p.add_argument("--user", default="Admin")
    p.add_argument("--dry-run", action="store_true", help="affiche sans rien créer ni modifier")
    a = p.parse_args()

    api = ZabbixAPI(url=a.url)
    api.login(user=a.user, password=getpass.getpass(f"Mot de passe Zabbix ({a.user}) : "))

    # Groupe d'hôtes : créé au premier passage seulement.
    groupes = api.hostgroup.get(filter={"name": [GROUPE]}, output=["groupid"])
    if groupes:
        gid = groupes[0]["groupid"]
    elif a.dry_run:
        gid = "?"
    else:
        gid = api.hostgroup.create(name=GROUPE)["groupids"][0]
        print(f"Groupe cree : {GROUPE}")

    modeles = api.template.get(filter={"host": [MODELE]}, output=["templateid"])
    if not modeles:
        raise SystemExit(f"Modele introuvable : {MODELE}")
    tid = modeles[0]["templateid"]

    with open(a.csv, newline="", encoding="utf-8") as f:
        routeurs = list(csv.DictReader(f))

    crees = maj = 0
    for r in routeurs:
        tags = tags_routeur(r)
        existe = api.host.get(filter={"host": [r["nom"]]}, output=["hostid"])
        if existe:
            # Hôte déjà présent (ex. R17, R21, R24 créés à la main) : on ne touche qu'aux tags.
            if a.dry_run:
                print(f"{r['nom']:>4} existe deja : ses tags seraient mis a jour")
            else:
                api.host.update(hostid=existe[0]["hostid"], tags=tags)
                print(f"{r['nom']:>4} existe deja : tags mis a jour")
            maj += 1
            continue
        if a.dry_run:
            print(f"{r['nom']:>4} serait cree ({r['ip_supervision']}, {r['region']}, {r['role']})")
            continue
        api.host.create(host=r["nom"], groups=[{"groupid": gid}], templates=[{"templateid": tid}],
                        tags=tags, interfaces=[interface_snmp(r["ip_supervision"])])
        crees += 1
        print(f"{r['nom']:>4} cree ({r['ip_supervision']})")

    api.logout()
    print(f"\nTermine : {crees} hote(s) cree(s), {maj} mis a jour.")


if __name__ == "__main__":
    main()

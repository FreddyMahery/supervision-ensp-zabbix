#!/usr/bin/env python3
"""Passe la collecte du trafic des interfaces de 3 minutes à 1 minute.

Le modèle officiel ``Huawei VRP by SNMP`` relève les compteurs « Bits received »
et « Bits sent » (``ifHCInOctets`` / ``ifHCOutOctets``) toutes les 3 minutes.
Un débit n'est connu qu'entre deux relevés : avec 3 minutes, un pic de trafic
ne peut pas être daté à mieux que 3 minutes près. Ce script :

1. passe ces deux prototypes d'éléments (règle de découverte des interfaces) à 1 minute ;
2. relance tout de suite la découverte des interfaces sur les routeurs du groupe,
   pour que le changement s'applique sans attendre la découverte horaire.

Usage (dans la VM)::

    ~/venv/bin/python scripts/regler_intervalles.py --dry-run   # affiche seulement
    ~/venv/bin/python scripts/regler_intervalles.py

Note : la campagne du 14 décembre 2026 a été réalisée **sans** ce réglage (3 min).

Dépendances : Python >= 3.11, zabbix_utils >= 2.0 (testé avec 2.0.5 et Zabbix 7.0.32 LTS).
"""

import argparse
import getpass

from zabbix_utils import ZabbixAPI

__version__ = "1.0.1"

MODELE = "Huawei VRP by SNMP"
GROUPE = "Routeurs eNSP"
CLES = ("net.if.in[", "net.if.out[")  # préfixes des clés « Bits received » et « Bits sent »


def main() -> None:
    """Met à jour l'intervalle des prototypes, puis relance la découverte des interfaces."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--url", default="http://localhost/zabbix")
    p.add_argument("--user", default="Admin")
    p.add_argument("--delai", default="1m", help="nouvel intervalle de collecte (défaut : 1m)")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()

    api = ZabbixAPI(url=a.url)
    api.login(user=a.user, password=getpass.getpass(f"Mot de passe Zabbix ({a.user}) : "))

    tpl = api.template.get(filter={"host": [MODELE]}, output=["templateid"])[0]["templateid"]
    protos = api.itemprototype.get(templateids=[tpl], output=["itemid", "key_", "delay", "name"])
    for x in (x for x in protos if x["key_"].startswith(CLES)):
        print(f"{x['name']:<55} {x['delay']:>4} -> {a.delai}")
        if not a.dry_run and x["delay"] != a.delai:
            api.itemprototype.update(itemid=x["itemid"], delay=a.delai)

    gid = api.hostgroup.get(filter={"name": [GROUPE]}, output=["groupid"])[0]["groupid"]
    regles = api.discoveryrule.get(groupids=[gid], filter={"key_": "net.if.discovery"}, output=["itemid"])
    print(f"Relance de la decouverte des interfaces sur {len(regles)} routeurs")
    if not a.dry_run and regles:
        # Tâche de type 6 = « Execute now » sur une règle de découverte.
        api.task.create([{"type": 6, "request": {"itemid": r["itemid"]}} for r in regles])
    print("Termine. Les nouveaux intervalles s'appliquent dans 1 a 2 minutes.")
    api.logout()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Provoque des pannes connues sur le lab eNSP et les note dans ``data/pannes.csv``.

Ce fichier est la **vérité terrain** du projet : pour chaque panne, il donne son
type, sa cible, son heure de début et de fin. L'analyse compare ensuite ce que
chaque méthode de détection a trouvé à cette liste.

Scénarios :

``lien_coeur``
    ``shutdown`` de R21 Ethernet0/0/1 (lien R21-R25, area 0) pendant 5 minutes.
``lien_instable``
    5 coupures de 20 s de R17 Ethernet0/0/1 (lien R17-R18, area 4), 40 s d'écart.
``pic_trafic``
    4 ``ping`` de 1400 octets en parallèle depuis la VM vers R16 (Toliara), 3 minutes.
``routeur_isole``
    R13 coupé de ses deux voisins (R14 E0/0/1 et R15 E0/0/0) pendant 5 minutes.
``routeur_arrete``
    R13 arrêté à la main dans eNSP : le script attend Entrée au début et à la fin.
``campagne``
    Enchaîne ``lien_coeur``, ``pic_trafic``, ``lien_instable`` et ``routeur_isole``
    ``--tours`` fois, avec ``--calme`` minutes de calme entre deux pannes.
``test``
    Vérifie la connexion telnet et l'accès à ``system-view`` sur les 4 routeurs.

Les interfaces sont coupées par telnet, avec un compte local dédié (``pannes``,
niveau 15) activé seulement sur R14, R15, R17 et R21 (voir
``configs/phase5-telnet-pannes.txt``). Le mot de passe est demandé au clavier et
n'est jamais écrit. Si le script est interrompu (Ctrl+C), les interfaces coupées
sont rétablies avant l'arrêt.

Usage (dans la VM)::

    ~/venv/bin/python scripts/provoquer_pannes.py test
    ~/venv/bin/python scripts/provoquer_pannes.py lien_coeur --dry-run
    ~/venv/bin/python scripts/provoquer_pannes.py campagne --tours 3 --calme 8

Dépendances : Python >= 3.11, bibliothèque standard seulement. Le module
``telnetlib`` a été retiré de Python 3.13 (PEP 594) : à partir de cette version,
installer le portage ``standard-telnetlib`` (déjà prévu dans ``requirements.txt``).
"""

import argparse
import csv
import getpass
import os
import subprocess
import sys
import time
import warnings
from collections.abc import Callable
from datetime import datetime

with warnings.catch_warnings():
    # telnetlib est déprécié depuis Python 3.11 et retiré en 3.13 (PEP 594).
    warnings.simplefilter("ignore", DeprecationWarning)
    try:
        import telnetlib
    except ModuleNotFoundError:  # Python >= 3.13
        sys.exit("telnetlib absent : installe le portage avec 'pip install standard-telnetlib'.")

__version__ = "1.2.0"

DOSSIER_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
FICHIER_PANNES = os.path.join(DOSSIER_DATA, "pannes.csv")
COLONNES = ["id", "scenario", "cible", "debut", "fin", "duree_s", "commentaire"]

#: Loopbacks de supervision des routeurs utilisés par les scénarios.
IP = {"R13": "1.255.0.13", "R14": "1.255.0.14", "R15": "1.255.0.15",
      "R16": "1.255.0.16", "R17": "1.255.0.17", "R21": "1.255.0.21"}
UTILISATEUR = "pannes"
MDP: str | None = None  # renseigné au démarrage par getpass
DRY = False             # True avec --dry-run : rien n'est envoyé ni écrit


# --------------------------------------------------------------------------- outils
def maintenant() -> str:
    """Renvoie l'heure locale au format ISO 8601 avec fuseau (ex. ``2026-12-14T11:56:23+03:00``)."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def log(msg: str) -> None:
    """Affiche un message précédé de l'heure, sans tampon (lisible en direct dans tmux)."""
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def attendre(secondes: float, quoi: str) -> None:
    """Attend en affichant un compte à rebours sur une seule ligne.

    Args:
        secondes: Durée de l'attente.
        quoi: Libellé affiché devant le compte à rebours.
    """
    fin = time.time() + secondes
    while True:
        reste = int(fin - time.time())
        if reste <= 0:
            break
        print(f"\r    {quoi} : encore {reste // 60:02d}:{reste % 60:02d}   ", end="", flush=True)
        time.sleep(min(5, reste))
    print("\r" + " " * 60 + "\r", end="", flush=True)


# --------------------------------------------------------------------------- telnet VRP
def vrp(routeur: str, commandes: list[str]) -> None:
    r"""Exécute des commandes en ``system-view`` sur un routeur Huawei VRP, par telnet.

    La session suit le dialogue VRP : ``Username:``, ``Password:``, invite ``<R21>``,
    puis ``system-view`` qui donne l'invite ``[R21]``. Les fins de ligne envoyées
    au login sont ``\r\n`` : VRP refuse l'authentification avec ``\n`` seul.

    Args:
        routeur: Nom du routeur (clé de :data:`IP`).
        commandes: Commandes à envoyer, dans l'ordre.

    Raises:
        RuntimeError: Si l'authentification ou le passage en ``system-view`` échoue.
        OSError: Si le routeur ne répond pas (délai de 15 s dépassé).
    """
    if DRY:
        log(f"(dry-run) {routeur} : {' ; '.join(commandes)}")
        return
    tn = telnetlib.Telnet(IP[routeur], 23, timeout=15)
    tn.read_until(b"Username:", 15)
    tn.write(UTILISATEUR.encode() + b"\r\n")
    tn.read_until(b"Password:", 15)
    tn.write(MDP.encode() + b"\r\n")
    idx, _, texte = tn.expect([rb"<[^>]+>", rb"\[Y/N\]", rb"(?i)fail|error"], 15)
    if idx == 1:  # « Change the password now? [Y/N] » : on garde le mot de passe actuel
        tn.write(b"N\n")
        tn.expect([rb"<[^>]+>"], 15)
    elif idx != 0:
        time.sleep(1)
        texte += tn.read_very_eager()
        tn.close()
        msg = texte.decode(errors="ignore").replace("\r", " ").replace("\n", " ").strip()
        raise RuntimeError(f"connexion telnet refusee sur {routeur} : {msg[-200:]}")
    tn.write(b"system-view\n")
    idx, _, sortie = tn.expect([rb"\[[^\]]+\]", rb"Error[^\r\n]*"], 10)
    if idx != 0:
        tn.close()
        raise RuntimeError(f"system-view refuse sur {routeur} (niveau de privilege du compte "
                           f"'{UTILISATEUR}' trop bas ?) : {sortie.decode(errors='ignore').strip()[-120:]}")
    for c in commandes:
        tn.write(c.encode() + b"\n")
        _, _, sortie = tn.expect([rb"\[[^\]]+\]"], 10)
        if b"Error" in sortie:
            log(f"ATTENTION {routeur} '{c}' : {sortie.decode(errors='ignore').strip()}")
    tn.write(b"return\n")
    tn.write(b"quit\n")
    tn.close()


def interface(routeur: str, nom: str, etat: str) -> None:
    """Coupe (``down``) ou rétablit (``up``) une interface, avec 3 essais.

    Args:
        routeur: Nom du routeur.
        nom: Nom VRP de l'interface (ex. ``Ethernet0/0/1``).
        etat: ``"down"`` pour ``shutdown``, ``"up"`` pour ``undo shutdown``.

    Raises:
        SystemExit: Après 3 échecs. Si l'interface devait être rétablie, un message
            demande de le faire à la main dans eNSP.
    """
    cmd = "shutdown" if etat == "down" else "undo shutdown"
    for _ in range(3):
        try:
            vrp(routeur, [f"interface {nom}", cmd, "quit"])
            log(f"{routeur} {nom} -> {cmd}")
            return
        except Exception as e:  # noqa: BLE001 - on réessaie quelle que soit l'erreur réseau
            log(f"echec telnet {routeur} ({e}), nouvel essai dans 10 s")
            time.sleep(10)
    if etat == "up":
        log(f"!!! IMPOSSIBLE de remettre {routeur} {nom} : fais 'undo shutdown' a la main dans eNSP !!!")
    raise SystemExit(1)


# --------------------------------------------------------------------------- pannes.csv
def noter(scenario: str, cible: str, debut: str, fin: str, commentaire: str = "") -> None:
    """Ajoute une panne à ``data/pannes.csv`` (créé avec son en-tête s'il n'existe pas).

    Args:
        scenario: Nom du scénario (ex. ``lien_coeur``).
        cible: Élément touché (ex. ``R21-R25``).
        debut: Heure de début, ISO 8601 avec fuseau.
        fin: Heure de fin, ISO 8601 avec fuseau.
        commentaire: Action réalisée, en clair.
    """
    os.makedirs(DOSSIER_DATA, exist_ok=True)
    nouveau = not os.path.exists(FICHIER_PANNES)
    n = 1
    if not nouveau:
        with open(FICHIER_PANNES, newline="", encoding="utf-8") as f:
            n = sum(1 for _ in csv.DictReader(f)) + 1
    duree = int((datetime.fromisoformat(fin) - datetime.fromisoformat(debut)).total_seconds())
    ligne = {"id": n, "scenario": scenario, "cible": cible, "debut": debut, "fin": fin,
             "duree_s": duree, "commentaire": commentaire}
    if DRY:
        log(f"(dry-run) pannes.csv <- {ligne}")
        return
    with open(FICHIER_PANNES, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLONNES)
        if nouveau:
            w.writeheader()
        w.writerow(ligne)
    log(f"Panne n°{n} notee : {scenario} {cible} ({duree} s)")


# --------------------------------------------------------------------------- scénarios
def lien_coeur(duree: int = 300) -> None:
    """Coupe le lien du cœur R21-R25 pendant ``duree`` secondes.

    OSPF doit faire passer le trafic par l'autre côté de l'anneau (R21-R23-R24-R22-R25).
    """
    log("PANNE lien du coeur R21-R25 (R21 Ethernet0/0/1)")
    debut = maintenant()
    interface("R21", "Ethernet0/0/1", "down")
    try:
        attendre(duree, "lien R21-R25 coupe")
    finally:
        interface("R21", "Ethernet0/0/1", "up")
    noter("lien_coeur", "R21-R25", debut, maintenant(), "shutdown R21 Ethernet0/0/1")


def lien_instable(coupures: int = 5, bas: int = 20, haut: int = 40) -> None:
    """Fait « clignoter » le lien R17-R18 : ``coupures`` coupures de ``bas`` secondes.

    Une coupure plus courte que l'intervalle de relevé SNMP (1 min) peut échapper au
    relevé de l'état de l'interface : c'est ce que ce scénario met en évidence.
    """
    log(f"PANNE lien instable R17-R18 ({coupures} coupures de {bas} s)")
    debut = maintenant()
    for i in range(coupures):
        interface("R17", "Ethernet0/0/1", "down")
        try:
            attendre(bas, f"coupure {i + 1}/{coupures}")
        finally:
            interface("R17", "Ethernet0/0/1", "up")
        if i < coupures - 1:
            attendre(haut, "lien revenu")
    noter("lien_instable", "R17-R18", debut, maintenant(), f"{coupures} x shutdown {bas} s")


def pic_trafic(duree: int = 180, flux: int = 4) -> None:
    """Génère un pic de trafic depuis la VM vers R16 (Toliara).

    ``flux`` processus ``ping`` envoient chacun 5 paquets de 1400 octets par seconde,
    soit environ 4 x 5 x 1428 x 8 ≈ 230 kbit/s aller, autant au retour, à travers le cœur
    puis l'ABR R14, seule porte de l'area 5. Sans privilège root, ``ping`` n'accepte pas d'intervalle
    inférieur à 0,2 s : on multiplie donc les flux.
    """
    log(f"PANNE pic de trafic VM -> R16 ({flux} pings de 1400 octets, {duree} s)")
    debut = maintenant()
    cmd = ["ping", "-q", "-s", "1400", "-i", "0.2", "-w", str(duree), IP["R16"]]
    if DRY:
        log(f"(dry-run) {flux} x {' '.join(cmd)}")
    else:
        procs = [subprocess.Popen(cmd, stdout=subprocess.DEVNULL) for _ in range(flux)]
        attendre(duree, "pic de trafic")
        for p in procs:
            p.wait()
    noter("pic_trafic", "VM-R16", debut, maintenant(), f"{flux} x ping -s 1400 -i 0.2")


def routeur_isole(duree: int = 300) -> None:
    """Isole R13 en coupant les deux liens qui le relient à R14 et R15.

    Vu de la supervision, l'effet est celui d'un routeur en panne (plus de ping ni
    de SNMP), avec en plus les alarmes « Link down » de ses deux voisins.
    """
    log("PANNE routeur R13 isole (R14 E0/0/1 + R15 E0/0/0 coupes)")
    debut = maintenant()
    interface("R14", "Ethernet0/0/1", "down")
    interface("R15", "Ethernet0/0/0", "down")
    try:
        attendre(duree, "R13 isole")
    finally:
        interface("R14", "Ethernet0/0/1", "up")
        interface("R15", "Ethernet0/0/0", "up")
    noter("routeur_isole", "R13", debut, maintenant(), "liens R13-R14 et R13-R15 coupes")


def routeur_arrete(duree: int = 300) -> None:
    """Arrêt manuel de R13 dans eNSP, horodaté par l'opérateur (touche Entrée)."""
    input("Dans eNSP : clic droit sur R13 > Arreter, puis appuie sur Entree ici... ")
    debut = maintenant()
    attendre(duree, "R13 arrete")
    input("Dans eNSP : clic droit sur R13 > Demarrer, puis appuie sur Entree ici... ")
    noter("routeur_arrete", "R13", debut, maintenant(), "arret manuel dans eNSP")


def test() -> None:
    """Vérifie telnet et ``system-view`` sur les 4 routeurs utilisés par les scénarios."""
    for r in ["R21", "R17", "R14", "R15"]:
        try:
            vrp(r, ["display clock"])
            log(f"{r} : telnet OK")
        except Exception as e:  # noqa: BLE001 - on affiche l'erreur et on passe au suivant
            log(f"{r} : ECHEC ({e})")


def campagne(tours: int, calme: int) -> None:
    """Enchaîne les 4 scénarios automatiques ``tours`` fois.

    Args:
        tours: Nombre de répétitions du cycle des 4 scénarios.
        calme: Minutes de calme entre deux pannes (sert de référence « normale »).
    """
    ordre: list[Callable[[], None]] = [lien_coeur, pic_trafic, lien_instable, routeur_isole]
    total = tours * len(ordre)
    log(f"Campagne : {total} pannes, {calme} min de calme entre deux (environ "
        f"{total * (calme + 5) // 60} h {total * (calme + 5) % 60} min)")
    k = 0
    for t in range(tours):
        for scen in ordre:
            k += 1
            log(f"--- panne {k}/{total} (tour {t + 1}) ---")
            scen()
            if k < total:
                attendre(calme * 60, "periode calme")
    log("Campagne terminee.")


SCENARIOS: dict[str, Callable[[], None]] = {
    "test": test, "lien_coeur": lien_coeur, "lien_instable": lien_instable, "pic_trafic": pic_trafic,
    "routeur_isole": routeur_isole, "routeur_arrete": routeur_arrete,
}


def main() -> None:
    """Analyse la ligne de commande, demande le mot de passe telnet, lance le scénario."""
    global MDP, DRY
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("scenario", choices=[*SCENARIOS, "campagne"])
    p.add_argument("--tours", type=int, default=3, help="répétitions du cycle (campagne)")
    p.add_argument("--calme", type=int, default=8, help="minutes de calme entre deux pannes")
    p.add_argument("--dry-run", action="store_true", help="affiche les actions sans les exécuter")
    a = p.parse_args()
    DRY = a.dry_run
    if a.scenario not in ("pic_trafic", "routeur_arrete") and not DRY:
        MDP = getpass.getpass(f"Mot de passe telnet ({UTILISATEUR}) : ")
    try:
        if a.scenario == "campagne":
            campagne(a.tours, a.calme)
        else:
            SCENARIOS[a.scenario]()
    except KeyboardInterrupt:
        print()
        log("Interrompu. Verifie dans eNSP que toutes les interfaces sont revenues (undo shutdown).")
        sys.exit(1)


if __name__ == "__main__":
    main()

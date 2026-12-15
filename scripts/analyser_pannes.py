#!/usr/bin/env python3
"""Détecte les pannes provoquées, regroupe les alarmes et compare le tout à la vérité terrain.

Entrées (``data/``) : ``pannes.csv``, ``mesures.csv``, ``alarmes.csv``,
``syslog_minute.csv`` et ``liens.csv``. L'analyse ne demande ni Zabbix ni le lab :
elle se relance à partir de ces seuls fichiers.

Sorties (``resultats/``) :

``resultats.md``
    Tableaux de détection, détail par scénario, sensibilité, regroupement.
``detections.csv``
    Pour chaque panne et chaque méthode : détectée ou non, délai de détection.
``incidents.csv``
    Incidents obtenus après regroupement des alarmes, et panne associée.
``chronologie.png``
    Mesures minute par minute, pannes (zones rouges) et détections.
``fenetres.csv``
    Table des caractéristiques par minute (entrée des deux méthodes).

Méthodes comparées, sur les mêmes fenêtres de 1 minute :

1. **Seuil** : une caractéristique dépasse sa moyenne + 3 écarts-types sur les
   60 minutes précédentes (score z glissant).
2. **IsolationForest** : forêt d'isolement non supervisée, apprise sur toutes les
   minutes analysées (option ``--mode calme`` : seulement sur la période calme
   précédant la première panne).
3. **Alarmes Zabbix brutes** : un problème Zabbix s'ouvre pendant la panne.

Règles d'évaluation :

* Les minutes anormales séparées de 2 minutes au plus forment une *détection*.
* Une panne est détectée si une détection recouvre l'intervalle
  [début - 3 min ; fin + 3 min]. La tolérance de 3 minutes est l'intervalle de
  collecte du trafic dans le modèle Zabbix : un débit SNMP ne peut pas être daté
  plus finement.
* Le délai est mesuré entre le début de la panne et la fin de la première minute
  anormale (ou l'heure de la première alarme Zabbix).
* Toute autre détection pendant la campagne est une *fausse alerte*.

Contrôle : les pannes et leurs fenêtres de tolérance couvrent l'essentiel de la
campagne. Les méthodes sont donc aussi comparées à un détecteur au hasard qui
signale la même part de minutes, et leur précision est mesurée à la minute
(voir :func:`controle`).

Regroupement : deux alarmes nées à moins de 2 minutes d'intervalle, sur le même
routeur ou sur deux routeurs voisins (``data/liens.csv``), appartiennent au même
incident (union-find sur le graphe « même cause probable »).

Usage::

    ~/venv/bin/pip install -r requirements.txt
    ~/venv/bin/python scripts/analyser_pannes.py
    ~/venv/bin/python scripts/analyser_pannes.py --contamination 0.10 --mode calme

Dépendances : Python >= 3.11, numpy, pandas >= 2.0, scikit-learn >= 1.3,
matplotlib >= 3.7 (testé avec pandas 3.0, scikit-learn 1.10, matplotlib 3.11, numpy 2.5).
"""

import argparse
import os

import matplotlib

matplotlib.use("Agg")  # rendu sans écran (VM en SSH) : doit précéder l'import de pyplot

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.ensemble import IsolationForest  # noqa: E402
from sklearn.preprocessing import StandardScaler  # noqa: E402

__version__ = "1.3.0"

RACINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DATA = os.path.join(RACINE, "data")
SORTIE = os.path.join(RACINE, "resultats")
FUSEAU = "Indian/Antananarivo"

AVANT, APRES = 180, 180  # tolérance autour d'une panne (s) = 1 intervalle de collecte du trafic
FUSION_MIN = 2           # minutes anormales séparées de <= 2 min = une seule détection
FENETRE_SEUIL = 60       # minutes d'historique de la règle de seuil
GROUPE_S = 120           # regroupement des alarmes : 2 minutes
CONTAMINATIONS = (0.05, 0.10, 0.15, 0.20)  # valeurs testées dans l'étude de sensibilité
TOLERANCES = ((180, 180), (0, 180), (0, 60))  # (avant, après) en s, testées dans le contrôle
TIRAGES = 1000          # tirages du détecteur au hasard (contrôle)

#: Caractéristiques calculées pour chaque minute (colonnes de ``fenetres.csv``).
CARACT = ["trafic_total", "trafic_max_lien", "variation_trafic", "interfaces_down", "changements_etat",
          "routeurs_injoignables", "syslog_lignes", "syslog_ospf", "syslog_interface"]


# --------------------------------------------------------------------------- chargement
def charger() -> tuple[pd.DataFrame, ...]:
    """Charge les cinq fichiers d'entrée.

    Returns:
        ``(pannes, mesures, alarmes, syslog, liens)``. Dans ``pannes``, les colonnes
        ``debut`` et ``fin`` sont converties en secondes Unix.
    """
    pannes = pd.read_csv(os.path.join(DATA, "pannes.csv"))
    for c in ("debut", "fin"):
        # Conversion indépendante de la résolution interne de pandas (ns en 2.x, s/µs en 3.x).
        pannes[c] = (pd.to_datetime(pannes[c], utc=True) - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(seconds=1)
    mes = pd.read_csv(os.path.join(DATA, "mesures.csv"))
    alarmes = pd.read_csv(os.path.join(DATA, "alarmes.csv"))
    sl = os.path.join(DATA, "syslog_minute.csv")
    syslog = pd.read_csv(sl) if os.path.exists(sl) else pd.DataFrame(
        columns=["minute", "routeur", "lignes", "lignes_ospf", "lignes_interface"])
    liens = pd.read_csv(os.path.join(DATA, "liens.csv"))
    return pannes, mes, alarmes, syslog, liens


# --------------------------------------------------------------------------- caractéristiques
def serie_par_element(mes: pd.DataFrame, mesure: str, index: pd.RangeIndex, limite: int) -> pd.DataFrame:
    """Met une mesure d'état (statut, ping) à la minute, pour chaque routeur et interface.

    Args:
        mes: Contenu de ``mesures.csv``.
        mesure: ``"statut"`` ou ``"ping"``.
        index: Minutes analysées (secondes Unix, pas de 60).
        limite: Nombre maximal de minutes sans relevé comblées par la dernière valeur.

    Returns:
        Une colonne par couple ``routeur|interface``, une ligne par minute.
    """
    d = mes[mes.mesure == mesure].copy()
    if d.empty:
        return pd.DataFrame(index=index)
    d["minute"] = d.horodatage // 60 * 60
    d["cle"] = d.routeur + "|" + d.interface.fillna("")
    t = d.pivot_table(index="minute", columns="cle", values="valeur", aggfunc="mean")
    return t.reindex(index).ffill(limit=limite)


def serie_debit(mes: pd.DataFrame, mesure: str, index: pd.RangeIndex) -> pd.DataFrame:
    """Met un débit à la minute en le répartissant sur son intervalle de mesure.

    Zabbix calcule un débit (bit/s) entre deux relevés d'un compteur SNMP
    (prétraitement *Change per second*) et l'horodate au second relevé. Ce débit
    est donc reporté sur toutes les minutes de l'intervalle (relevé précédent,
    relevé] ; sinon un pic de trafic apparaîtrait avec le retard d'un intervalle
    de collecte (3 minutes dans le modèle).

    Args:
        mes: Contenu de ``mesures.csv``.
        mesure: ``"bits_in"`` ou ``"bits_out"``.
        index: Minutes analysées (secondes Unix, pas de 60).

    Returns:
        Une colonne par couple ``routeur|interface``, une ligne par minute.
    """
    d = mes[mes.mesure == mesure].sort_values("horodatage")
    cols = {}
    for cle, g in d.groupby(d.routeur + "|" + d.interface.fillna("")):
        t, v = g.horodatage.to_numpy(), g.valeur.to_numpy(dtype=float)
        if len(t) < 2:
            continue
        pas = np.median(np.diff(t))
        prec = np.concatenate([[t[0] - pas], t[:-1]])
        serie = pd.Series(np.nan, index=index)
        for p0, p1, val in zip(prec, t, v, strict=True):
            if p1 - p0 > 3 * pas:  # trou de collecte : on ne remplit qu'un intervalle normal
                p0 = p1 - pas
            serie[(index + 60 > p0) & (index < p1)] = val
        cols[cle] = serie
    return pd.DataFrame(cols, index=index)


def fenetres(mes: pd.DataFrame, syslog: pd.DataFrame, t0: int, t1: int) -> pd.DataFrame:
    """Calcule les caractéristiques de chaque minute de la période ``[t0, t1]``.

    Returns:
        Une ligne par minute (index en secondes Unix) et les colonnes de :data:`CARACT`.
    """
    index = pd.RangeIndex(t0 // 60 * 60, t1 // 60 * 60 + 60, 60)
    bits = serie_debit(mes, "bits_in", index)
    statut = serie_par_element(mes, "statut", index, 2)
    ping = serie_par_element(mes, "ping", index, 2)
    f = pd.DataFrame(index=index)
    f["trafic_total"] = bits.sum(axis=1, min_count=1)
    f["trafic_max_lien"] = bits.max(axis=1)
    f["variation_trafic"] = f.trafic_total.diff().abs()
    f["interfaces_down"] = (statut == 2).sum(axis=1)            # ifOperStatus = down(2)
    f["changements_etat"] = statut.diff().abs().gt(0).sum(axis=1)
    f["routeurs_injoignables"] = (ping == 0).sum(axis=1)
    s = syslog.groupby("minute")[["lignes", "lignes_ospf", "lignes_interface"]].sum()
    s = s.reindex(index).fillna(0)
    f["syslog_lignes"], f["syslog_ospf"], f["syslog_interface"] = s.lignes, s.lignes_ospf, s.lignes_interface
    f = f.ffill().fillna(0)
    f.index.name = "minute"
    return f


# --------------------------------------------------------------------------- méthodes
def methode_seuil(f: pd.DataFrame) -> pd.Series:
    """Règle de référence : score z glissant sur l'heure précédente.

    Une minute est anormale si au moins une caractéristique dépasse
    moyenne + 3 écarts-types des :data:`FENETRE_SEUIL` minutes précédentes.
    Quand l'écart-type est nul (mesure restée constante), toute hausse compte.

    Returns:
        Un booléen par minute (``True`` = anormale).
    """
    hist = f[CARACT].shift(1).rolling(FENETRE_SEUIL, min_periods=10)
    moy, ecart = hist.mean(), hist.std().fillna(0)
    depasse = f[CARACT] > moy + 3 * ecart
    depasse &= f[CARACT] > moy
    return depasse.any(axis=1)


def methode_isolation(f: pd.DataFrame, debut_campagne: int, contamination: float,
                      mode: str = "tout") -> pd.Series:
    """Détection par forêt d'isolement (``sklearn.ensemble.IsolationForest``).

    Les caractéristiques sont centrées-réduites, puis 300 arbres isolent les
    points par coupes aléatoires : une minute isolée en peu de coupes est anormale.
    ``contamination`` fixe la part de minutes déclarées anormales.

    Args:
        f: Table des caractéristiques (sortie de :func:`fenetres`).
        debut_campagne: Début de la première panne, en secondes Unix.
        contamination: Part attendue de minutes anormales (entre 0 et 0,5).
        mode: ``"tout"`` (non supervisé, sur toute la période) ou ``"calme"``
            (appris sur la période calme avant la première panne). Limite du mode
            ``"calme"`` : une caractéristique constante pendant l'apprentissage
            n'est jamais utilisée par les arbres, ses hausses passent inaperçues.

    Returns:
        Un booléen par minute (``True`` = anormale).
    """
    X = StandardScaler().fit_transform(f[CARACT].to_numpy(dtype=float))
    apprentissage = X
    if mode == "calme":
        calme = f.index < debut_campagne - 60
        if calme.sum() >= 20:
            apprentissage = X[calme]
        else:
            print("  (moins de 20 minutes calmes avant la campagne : apprentissage sur toute la periode)")
    modele = IsolationForest(n_estimators=300, contamination=contamination, random_state=42)
    modele.fit(apprentissage)
    return pd.Series(modele.predict(X) == -1, index=f.index)


# --------------------------------------------------------------------------- évaluation
def episodes(drapeaux: pd.Series) -> list[tuple[int, int]]:
    """Regroupe les minutes anormales en détections.

    Args:
        drapeaux: Un booléen par minute (index en secondes Unix).

    Returns:
        Liste de ``(début, fin)`` en secondes ; deux minutes anormales séparées de
        :data:`FUSION_MIN` minutes au plus appartiennent à la même détection.
    """
    eps: list[list[int]] = []
    for m in drapeaux[drapeaux].index:
        if eps and m - eps[-1][1] <= FUSION_MIN * 60:
            eps[-1][1] = m
        else:
            eps.append([m, m])
    return [(a, b + 60) for a, b in eps]


def evaluer(eps: list[tuple[int, int]], pannes: pd.DataFrame, t_debut: int, t_fin: int,
            fin_bucket: bool = True, avant: int = AVANT, apres: int = APRES) -> tuple[pd.DataFrame, int]:
    """Compare des détections à la vérité terrain.

    Args:
        eps: Détections ``(début, fin)`` en secondes.
        pannes: Vérité terrain (``debut`` et ``fin`` en secondes).
        t_debut: Début de la campagne : les fausses alertes sont comptées après.
        t_fin: Fin de la campagne.
        fin_bucket: ``True`` pour dater une détection à la fin de sa première minute
            (méthodes par minute), ``False`` pour l'heure exacte (alarmes Zabbix).
        avant: Tolérance avant le début de la panne, en secondes.
        apres: Tolérance après la fin de la panne, en secondes.

    Returns:
        ``(detail, fausses)`` : une ligne par panne (``detectee``, ``delai_s``) et le
        nombre de détections qui ne recouvrent aucune panne.
    """
    lignes, utiles = [], set()
    for _, p in pannes.iterrows():
        a, b = p.debut - avant, p.fin + apres
        touches = [i for i, (x, y) in enumerate(eps) if x < b and y > a]
        utiles.update(touches)
        if touches:
            premier = min(max(eps[i][0], a) for i in touches)
            detection = premier + (60 if fin_bucket else 0)
            lignes.append((p.id, p.scenario, True, max(0, detection - p.debut)))
        else:
            lignes.append((p.id, p.scenario, False, np.nan))
    fausses = sum(1 for i, (x, _) in enumerate(eps) if i not in utiles and t_debut <= x <= t_fin)
    return pd.DataFrame(lignes, columns=["id", "scenario", "detectee", "delai_s"]), fausses


# --------------------------------------------------------------------------- contrôle
def dans_une_panne(minutes: np.ndarray, pannes: pd.DataFrame, apres: int = 0) -> np.ndarray:
    """Indique, pour chaque minute, si elle recouvre une panne (sans tolérance avant).

    Args:
        minutes: Débuts de minute, en secondes Unix.
        pannes: Vérité terrain.
        apres: Marge ajoutée après la fin de chaque panne, en secondes.

    Returns:
        Un booléen par minute.
    """
    res = np.zeros(len(minutes), dtype=bool)
    for _, p in pannes.iterrows():
        res |= (minutes + 60 > p.debut) & (minutes < p.fin + apres)
    return res


def controle(f: pd.DataFrame, drapeaux: dict, pannes: pd.DataFrame, t_debut: int, t_fin: int) -> dict:
    """Vérifie que les méthodes font mieux qu'un détecteur au hasard.

    Pendant la campagne, les pannes occupent près de la moitié des minutes et les
    fenêtres de tolérance presque tout le reste : compter les pannes « touchées »
    ne suffit donc pas. Trois contrôles :

    1. **Précision à la minute** : part des minutes signalées qui tombent dans une
       panne, à comparer à la part des minutes de la campagne qui sont en panne.
    2. **Détecteur au hasard** : :data:`TIRAGES` tirages qui signalent la même part
       de minutes que la méthode, évalués avec les mêmes règles.
    3. **Tolérance** : le décompte refait pour chaque couple de :data:`TOLERANCES`.

    Returns:
        Un dictionnaire prêt pour :func:`rapport`.
    """
    idx = f.index.to_numpy()
    camp = (idx >= t_debut) & (idx <= t_fin)
    base = float(dans_une_panne(idx[camp], pannes).mean())
    couverture = np.zeros(int(camp.sum()), dtype=bool)
    for _, p in pannes.iterrows():
        couverture |= (idx[camp] + 60 > p.debut - AVANT) & (idx[camp] < p.fin + APRES)
    rng = np.random.default_rng(42)
    lignes, tolerances = [], []
    for nom, d in drapeaux.items():
        m = idx[camp & d.to_numpy()]
        precision = float(dans_une_panne(m, pannes).mean()) if len(m) else float("nan")
        obs, fa_obs = evaluer(episodes(d), pannes, t_debut, t_fin)
        taux = float(d.mean())
        det_h, fa_h = [], []
        for _ in range(TIRAGES):
            h = pd.Series(rng.random(len(idx)) < taux, index=f.index)
            r, fx = evaluer(episodes(h), pannes, t_debut, t_fin)
            det_h.append(int(r.detectee.sum()))
            fa_h.append(fx)
        det_h, fa_h = np.array(det_h), np.array(fa_h)
        p_hasard = float(np.mean((det_h >= obs.detectee.sum()) & (fa_h <= fa_obs)))
        lignes.append((nom, len(m), precision, taux, det_h.mean(), fa_h.mean(), p_hasard))
        for av, apr in TOLERANCES:
            r, fx = evaluer(episodes(d), pannes, t_debut, t_fin, avant=av, apres=apr)
            tolerances.append((nom, av, apr, int(r.detectee.sum()), fx))
    return {"base": base, "couverture": float(couverture.mean()), "lignes": lignes, "tolerances": tolerances}


# --------------------------------------------------------------------------- regroupement
def regrouper(alarmes: pd.DataFrame, liens: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Regroupe les alarmes en incidents par proximité temporelle et topologique.

    Deux alarmes sont liées si elles naissent à moins de :data:`GROUPE_S` secondes
    d'intervalle, sur le même routeur ou sur deux routeurs voisins. Les incidents
    sont les composantes connexes de ces liaisons (structure union-find).

    Returns:
        ``(alarmes, incidents)`` : les alarmes avec leur numéro d'incident, et une
        ligne par incident (début, dernière alarme, nombre d'alarmes, routeurs).
    """
    voisins = set()
    for _, lien in liens.iterrows():
        voisins |= {(lien.routeur_a, lien.routeur_b), (lien.routeur_b, lien.routeur_a)}
    a = alarmes.sort_values("debut").reset_index(drop=True)
    parent = list(range(len(a)))

    def racine(i: int) -> int:
        """Renvoie le représentant de l'incident de l'alarme ``i`` (avec compression de chemin)."""
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    t, r = a.debut.to_numpy(), a.routeur.to_numpy()
    for i in range(len(a)):
        j = i + 1
        while j < len(a) and t[j] - t[i] <= GROUPE_S:
            if r[i] == r[j] or (r[i], r[j]) in voisins:
                parent[racine(j)] = racine(i)
            j += 1
    a["incident"] = [racine(i) for i in range(len(a))]
    inc = a.groupby("incident").agg(debut=("debut", "min"), fin_alarmes=("debut", "max"),
                                     alarmes=("eventid", "count"),
                                     routeurs=("routeur", lambda s: " ".join(sorted(set(s)))),
                                     exemple=("nom", "first")).reset_index(drop=True)
    inc.index = inc.index + 1
    inc.index.name = "incident"
    return a, inc


def associer(debuts_fins: list[tuple[int, int]], pannes: pd.DataFrame) -> list:
    """Associe chaque intervalle ``(début, fin)`` à la première panne qu'il recouvre.

    Returns:
        Pour chaque intervalle, l'``id`` de la panne, ou ``None``.
    """
    res = []
    for x, y in debuts_fins:
        pid = None
        for _, p in pannes.iterrows():
            if x < p.fin + APRES and y > p.debut - AVANT:
                pid = p.id
                break
        res.append(pid)
    return res


# --------------------------------------------------------------------------- sorties
def _delai(d: float) -> str:
    """Formate un délai moyen en secondes (``-`` s'il n'y a aucune détection)."""
    return "-" if np.isnan(d) else f"{d:.0f} s"


def rapport(pannes, resultats, tableau, sensibilite, mode, al_g, inc, faux_z, ctrl) -> str:
    """Rédige ``resultats.md`` (tableaux Markdown) et renvoie son texte."""
    n_al, n_inc = len(al_g), len(inc)
    lies = inc.dropna(subset=["panne"])
    avant = al_g.assign(p=associer(list(zip(al_g.debut, al_g.debut + 60, strict=True)), pannes)).dropna(subset=["p"])
    types = ", ".join(f"{k} x{v}" for k, v in pannes.scenario.value_counts().items())
    md = ["# Resultats sur les pannes provoquees", "",
          f"{len(pannes)} pannes provoquees ({types}).", "",
          "## Detection", "",
          "| Methode | Pannes detectees | Fausses alertes | Delai moyen de detection |",
          "| --- | --- | --- | --- |"]
    md += [f"| {nom} | {d} / {n} | {fa} | {_delai(dl)} |" for nom, d, n, fa, dl in tableau]
    md += ["", "Detail par scenario (pannes detectees) :", "",
           "| Scenario | " + " | ".join(resultats) + " |", "| --- |" + " --- |" * len(resultats)]
    for scen in pannes.scenario.unique():
        cases = [f"{int(v[v.scenario == scen].detectee.sum())} / {int((v.scenario == scen).sum())}"
                 for v in resultats.values()]
        md.append(f"| {scen} | " + " | ".join(cases) + " |")
    md += ["", f"Sensibilite d'IsolationForest au parametre de contamination (mode {mode}) :", "",
           "| Contamination | Pannes detectees | Fausses alertes | Delai moyen |", "| --- | --- | --- | --- |"]
    md += [f"| {c:.2f} | {dc.detectee.sum()} / {len(pannes)} | {fc} | {_delai(dc.delai_s.mean())} |"
           for c, dc, fc in sensibilite]
    md += ["", "## Regroupement des alarmes", "",
           "| | Avant regroupement | Apres regroupement |", "| --- | --- | --- |",
           f"| Alarmes / incidents | {n_al} alarmes | {n_inc} incidents |",
           f"| Lies a une panne | {len(avant)} alarmes | {len(lies)} incidents |",
           f"| Moyenne par panne detectee | {len(avant) / max(1, avant.p.nunique()):.1f} alarmes | "
           f"{len(lies) / max(1, lies.panne.nunique()):.1f} incidents |",
           f"| Bruit (hors panne) | {n_al - len(avant)} alarmes | {faux_z} incidents |", "",
           f"Reduction du nombre d'elements a traiter : {100 * (1 - n_inc / max(1, n_al)):.0f} %.", ""]
    n = len(pannes)
    md += ["## Controle : mieux que le hasard ?", "",
           f"Pendant la campagne, {100 * ctrl['base']:.0f} % des minutes sont en panne et "
           f"{100 * ctrl['couverture']:.0f} % tombent dans une fenetre de tolerance (3 min avant, 3 min apres).",
           "Un detecteur au hasard qui signale la meme part de minutes est evalue avec les memes regles "
           f"({TIRAGES} tirages).", "",
           "| Methode | Minutes signalees | Dont en panne (precision) | Hasard : pannes detectees | "
           "Hasard : fausses alertes | Probabilite de faire aussi bien au hasard |",
           "| --- | --- | --- | --- | --- | --- |"]
    md += [f"| {nom} | {nb} | {100 * pr:.0f} % (hasard : {100 * ctrl['base']:.0f} %) | {dh:.1f} / {n} | "
           f"{fh:.1f} | {100 * ph:.1f} % |" for nom, nb, pr, _, dh, fh, ph in ctrl["lignes"]]
    md += ["", "Decompte selon la tolerance (avant / apres la panne, en secondes) :", "",
           "| Methode | Avant | Apres | Pannes detectees | Fausses alertes |", "| --- | --- | --- | --- | --- |"]
    md += [f"| {nom} | {av} | {ap} | {d} / {n} | {fa} |" for nom, av, ap, d, fa in ctrl["tolerances"]]
    md.append("")
    texte = "\n".join(md)
    with open(os.path.join(SORTIE, "resultats.md"), "w", encoding="utf-8") as fh:
        fh.write(texte)
    return texte


def figure(f: pd.DataFrame, pannes: pd.DataFrame, drapeaux: dict, al: pd.DataFrame) -> None:
    """Trace ``chronologie.png`` : 4 mesures, les pannes en rouge et les détections."""
    x = pd.to_datetime(f.index, unit="s", utc=True).tz_convert(FUSEAU)
    traces = ["trafic_total", "interfaces_down", "routeurs_injoignables", "syslog_lignes"]
    fig, axes = plt.subplots(len(traces) + 1, 1, figsize=(14, 11), sharex=True)
    for ax, c in zip(axes, traces, strict=False):
        ax.plot(x, f[c], lw=1, color="#1F65F4")
        ax.set_ylabel(c.replace("_", " "), fontsize=8)
    for ax in axes:
        for _, p in pannes.iterrows():
            ax.axvspan(pd.Timestamp(p.debut, unit="s", tz="UTC").tz_convert(FUSEAU),
                       pd.Timestamp(p.fin, unit="s", tz="UTC").tz_convert(FUSEAU), color="#F2B8B5", alpha=0.5, lw=0)
    ax = axes[-1]
    for k, d in enumerate(drapeaux.values()):
        ax.scatter(x[d.to_numpy()], np.full(int(d.sum()), k), s=8, marker="|", color=["#E8710A", "#12B5CB"][k])
    ax.scatter(pd.to_datetime(al.debut, unit="s", utc=True).dt.tz_convert(FUSEAU), np.full(len(al), 2),
               s=8, marker="|", color="#5F6368")
    ax.set_yticks([0, 1, 2], ["Seuil", "IsolationForest", "Alarmes Zabbix"], fontsize=8)
    ax.set_ylim(-0.5, 2.5)
    axes[0].set_title("Pannes provoquees (zones rouges) et detections minute par minute")
    fig.tight_layout()
    fig.savefig(os.path.join(SORTIE, "chronologie.png"), dpi=120)


# --------------------------------------------------------------------------- main
def main() -> None:
    """Enchaîne chargement, caractéristiques, détection, regroupement et sorties."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--contamination", type=float, default=0.15,
                    help="part des minutes que le modele considere comme anormales")
    ap.add_argument("--mode", choices=["tout", "calme"], default="tout",
                    help="apprentissage d'IsolationForest : toute la periode ou periode calme")
    ap.add_argument("--avant-campagne", type=int, default=30,
                    help="minutes de periode calme analysees avant la premiere panne (ecarte le "
                         "redemarrage du lab de 11 h 10, qui n'est pas une panne provoquee)")
    a = ap.parse_args()
    os.makedirs(SORTIE, exist_ok=True)

    pannes, mes, alarmes, syslog, liens = charger()
    t0 = int(max(mes.horodatage.min(), pannes.debut.min() - a.avant_campagne * 60))
    t1 = int(max(mes.horodatage.max(), pannes.fin.max() + 600))
    debut_camp, fin_camp = pannes.debut.min() - 300, pannes.fin.max() + 600
    print(f"{len(pannes)} pannes, {len(mes)} mesures, {len(alarmes)} alarmes")

    f = fenetres(mes, syslog, t0, t1)
    f.to_csv(os.path.join(SORTIE, "fenetres.csv"))

    # 1 et 2 : méthodes par minute.
    resultats, tableau = {}, []
    drapeaux = {"Seuil (moyenne + 3 sigma)": methode_seuil(f),
                f"IsolationForest (contamination {a.contamination})":
                    methode_isolation(f, pannes.debut.min(), a.contamination, a.mode)}
    for nom, d in drapeaux.items():
        det, fausses = evaluer(episodes(d), pannes, debut_camp, fin_camp)
        resultats[nom] = det
        tableau.append((nom, det.detectee.sum(), len(pannes), fausses, det.delai_s.mean()))

    # 3 : alarmes Zabbix, puis regroupement en incidents.
    al = alarmes[(alarmes.debut >= debut_camp) & (alarmes.debut <= fin_camp)].copy()
    det, _ = evaluer([(x, x + 60) for x in al.debut], pannes, debut_camp, fin_camp, fin_bucket=False)
    resultats["Alarmes Zabbix brutes"] = det
    al_g, inc = regrouper(al, liens)
    inc["panne"] = associer(list(zip(inc.debut, inc.fin_alarmes + 60, strict=True)), pannes)
    faux_z = int(inc.panne.isna().sum())  # fausse alerte Zabbix = incident sans panne
    tableau.append(("Alarmes Zabbix brutes", det.detectee.sum(), len(pannes), faux_z, det.delai_s.mean()))

    sensibilite = []
    for c in CONTAMINATIONS:
        dc, fc = evaluer(episodes(methode_isolation(f, pannes.debut.min(), c, a.mode)), pannes, debut_camp, fin_camp)
        sensibilite.append((c, dc, fc))

    # Sorties.
    pd.concat({k: v.set_index(["id", "scenario"]) for k, v in resultats.items()}, axis=1) \
        .to_csv(os.path.join(SORTIE, "detections.csv"))
    inc_out = inc.copy()
    for c in ("debut", "fin_alarmes"):
        inc_out[c] = pd.to_datetime(inc_out[c], unit="s", utc=True).dt.tz_convert(FUSEAU)
    inc_out.to_csv(os.path.join(SORTIE, "incidents.csv"))
    ctrl = controle(f, drapeaux, pannes, debut_camp, fin_camp)
    print(rapport(pannes, resultats, tableau, sensibilite, a.mode, al_g, inc, faux_z, ctrl))
    figure(f, pannes, drapeaux, al)
    print(f"\nFichiers ecrits dans {os.path.normpath(SORTIE)}")


if __name__ == "__main__":
    main()

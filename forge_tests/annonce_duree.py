"""TF-3268 — la durée d'un audit s'annonce AU LANCEMENT, avant le premier pan.

Le 17/12/2026, sur un produit React 16 + .NET Framework (`node_modules` et 4 builds archivés sous
la racine), `python -m forge_tests <racine>` a annoncé 24 pans, une cadence de 0,1 pan/min et une
fin prévue ~236 minutes plus tard. La durée n'était connue qu'après le premier pan fini (« non
estimable (cadence à venir) » avant) : la session a arrêté l'audit puis l'a relancé avec
`--pans front interface` (~17 minutes). Avec l'estimation au lancement, la décision se prend avant
d'avoir perdu le premier pan, et au-delà de `SEUIL_PROPOSITION_MIN` minutes l'annonce propose des
pans tirés du PÉRIMÈTRE du projet (ceux dont l'adaptateur PROUVE que le projet porte le sujet).

Ce module ne mesure rien et ne lance aucun pan. Tout sort sur stderr : `--json` garde un stdout
parsable.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path

# Loi n° 4 du pilot — une donnée volatile est une donnée : la cadence de référence vit ici,
# éditable, datée et sourcée, jamais recopiée dans un message. Une SEULE mesure la fonde, d'où le
# libellé « estimation a priori » : elle s'écarte d'un produit à l'autre, et la cadence mesurée
# par l'avancement (`forge_tests.avancement`) la remplace dès le premier pan fini.
CADENCE_DE_REFERENCE = {
    "minutes_par_pan": 10.0,
    "releve_le": "2026-12-17",
    "source": "retour du 17/12/2026 sur un produit React 16 + .NET Framework : 24 pans, "
    "0,1 pan/min, ~236 min annoncées (mesure unique, non rejouée)",
}

# « au-delà de 30 minutes estimées » (décision R-58 du 18/12/2026) : strictement supérieur.
SEUIL_PROPOSITION_MIN = 30


def estimer_minutes(nombre_de_pans: int) -> int:
    """Durée a priori, en minutes entières, de `nombre_de_pans` pans."""
    return math.ceil(nombre_de_pans * CADENCE_DE_REFERENCE["minutes_par_pan"])


def pans_du_perimetre(cible: Path, retenus: Sequence[object]) -> dict[str, list[str]]:
    """Classe les pans retenus selon ce que l'adaptateur PROUVE du périmètre du projet.

    - `presents` : `sans_objet(cible)` rend None — le projet porte le sujet du pan ;
    - `sans_objet` : l'adaptateur a la preuve positive que le projet ne le porte pas ;
    - `indecidables` : pas de `sans_objet` (le pan juge son périmètre en se jouant), ou une
      exception à la lecture — le pan n'est ni proposé ni écarté sur une supposition.
    """
    classes: dict[str, list[str]] = {"presents": [], "sans_objet": [], "indecidables": []}
    for module in retenus:
        pan = str(getattr(module, "PAN", ""))
        decider = getattr(module, "sans_objet", None)
        if decider is None:
            classes["indecidables"].append(pan)
            continue
        try:
            motif = decider(cible)
        except Exception:  # noqa: BLE001 — une lecture qui échoue ne décide de rien
            classes["indecidables"].append(pan)
            continue
        classes["sans_objet" if motif else "presents"].append(pan)
    return classes


def annonce(
    cible: Path, retenus: Sequence[object], maintenant: datetime | None = None
) -> list[str]:
    """Les lignes d'annonce de l'audit ; vide quand aucun pan n'est retenu."""
    n = len(retenus)
    if n == 0:
        return []
    maintenant = maintenant or datetime.now()
    total = estimer_minutes(n)
    fin = (maintenant + timedelta(minutes=total)).strftime("%H:%M")
    lignes = [
        f"[TF-3268] Durée estimée de l'audit : {n} pan(s) × ~"
        f"{CADENCE_DE_REFERENCE['minutes_par_pan']:g} min = ~{total} min, fin vers {fin}. "
        f"Estimation a priori (cadence de référence relevée le "
        f"{CADENCE_DE_REFERENCE['releve_le']} : {CADENCE_DE_REFERENCE['source']}) ; "
        "la cadence mesurée la remplace dès le premier pan fini."
    ]
    if total <= SEUIL_PROPOSITION_MIN:
        return lignes

    classes = pans_du_perimetre(cible, retenus)
    presents = classes["presents"]
    lignes.append(
        f"[TF-3268] Plus de {SEUIL_PROPOSITION_MIN} min estimées : un audit ciblé par `--pans` "
        "est la voie normale quand la demande ne vise pas tout le projet."
    )
    if presents:
        duree = estimer_minutes(len(presents))
        lignes.append(
            f"[TF-3268] Pans dont le périmètre est PRÉSENT sur ce projet "
            f"({len(presents)}, ~{duree} min) : `uv run python -m forge_tests {cible} "
            f"--pans {' '.join(presents)}`"
        )
    else:
        lignes.append(
            "[TF-3268] Aucun pan ne prouve d'avance que son périmètre est présent : choisir "
            "les pans que la demande vise dans la liste de `--help`."
        )
    if classes["indecidables"]:
        lignes.append(
            "[TF-3268] Périmètre NON décidable sans jouer le pan (à ajouter si la demande le "
            f"vise) : {' '.join(classes['indecidables'])}"
        )
    if classes["sans_objet"]:
        lignes.append(
            f"[TF-3268] {len(classes['sans_objet'])} pan(s) sans objet sur ce projet (preuve "
            "positive de l'adaptateur, non proposés) : " + " ".join(classes["sans_objet"])
        )
    return lignes


def annoncer(cible: Path, retenus: Sequence[object]) -> list[str]:
    """Écrit l'annonce sur stderr (stdout reste celui du rapport) et la rend."""
    lignes = annonce(cible, retenus)
    for ligne in lignes:
        print(ligne, file=sys.stderr, flush=True)
    return lignes

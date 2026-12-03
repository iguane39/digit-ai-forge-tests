"""Le parcours Python autonome d un produit, joue sous trace par cet audit — TF-3028.

LE FAIT (Produit-82, 02/12/2026). Le pan `controles` (TF-3015) lit les gestes d un parcours dans une
trace Playwright : celle de la suite e2e JavaScript qu il joue, ou les archives que le produit
déclare. Joue sur deux copies servies de Produit-82, il a rendu SKIP « aucun parcours mesuré —
dépendances front non installées ». Les parcours de ce produit sont six scripts Python autonomes
(`from playwright.sync_api import sync_playwright`, `nav.new_context(...)`, lancés par
`python <script> --portail <url>`), pas des tests pytest, et aucun n écrit de trace : le pan ne
pouvait rien lire sans que le produit réécrive ses scripts.

Ce module joue la commande que le produit déclare (`FORGE_TESTS_PARCOURS_PYTHON`, dans
`<projet>/.env.forge-tests` ou l environnement) dans un processus dont `PYTHONPATH` porte en tête le
dossier `injection_parcours/`. L interpréteur y charge `sitecustomize`, qui démarre
`context.tracing` à chaque contexte ouvert et écrit l archive à sa fermeture, dans un dossier
temporaire HORS du projet (G-1). Le pan lit ensuite ces archives comme celles de
`FORGE_TESTS_PARCOURS_TRACES`. Le script du produit n est ni lu ni modifié.

Rien n est deviné : une commande qui ne laisse aucune archive, un parcours qui échoue, une injection
qui n a pas pu se brancher se DISENT au rapport, avec la variable qui débloque.
"""

from __future__ import annotations

import atexit
import os
import re
import shlex
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from forge_tests import trace_parcours

#: La commande de parcours Python du produit : un interpréteur, un script, ses paramètres. Elle se
#: joue depuis la racine auditée ; son premier mot est l interpréteur qui porte Playwright.
VARIABLE = "FORGE_TESTS_PARCOURS_PYTHON"

#: Le dossier qui porte `sitecustomize.py`, posé en tête de `PYTHONPATH` du parcours.
INJECTION = Path(__file__).resolve().parent / "injection_parcours"
#: Où l injection écrit ses archives ; lu par `sitecustomize` dans l environnement du parcours.
VARIABLE_DOSSIER = "FORGE_TESTS_TRACE_DOSSIER"
DOMAINE = "parcours-python"

NON_JUGE = [
    "parcours-python : l injection ne trace que l API SYNCHRONE de Playwright pour Python "
    "(`sync_playwright` : `Browser.new_context`, `Browser.new_page`, "
    "`BrowserType.launch_persistent_context`) ; un parcours en `async_playwright`, ou lancé par un "
    "interpréteur qui ignore PYTHONPATH (`-I`, `-E`), n écrit aucune trace — le pan le dit, il ne "
    "le devine pas",
    "parcours-python : la commande déclarée est jouée telle quelle depuis la racine auditée, avec "
    "l environnement de l audit ; ce qu elle écrit chez le produit (rapport, base) est son fait, "
    "et la forge n en répond pas",
    "parcours-python : un parcours interrompu par le délai de l audit (FORGE_TESTS_DELAI_FRONT_S) "
    "perd la trace des contextes encore ouverts ; un parcours qui échoue avant sa fin garde les "
    "gestes joués jusque-là, et le rapport nomme son échec",
]

_TYPE_D_ERREUR = re.compile(r"^[A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt)\b")


@dataclass
class Joue:
    """Ce que le parcours Python a laissé : ses archives, son code de sortie, ce qu il faut dire."""

    commande: str
    archives: list[Path] = field(default_factory=list)
    code: int | None = None
    notes: list[str] = field(default_factory=list)
    #: Pourquoi aucune archive n est lisible ; None quand il y en a au moins une.
    motif: str | None = None


_JOUES: dict[tuple[str, str], Joue] = {}
_DOSSIERS: list[Path] = []


def commande_declaree(cible: Path) -> str:
    """La commande déclarée par le produit (contrat du projet chargé), ou vide."""
    from forge_tests.authentification import charger_env

    charger_env(cible)
    return (os.environ.get(VARIABLE) or "").strip()


def decouper(commande: str) -> list[str]:
    """La commande en arguments, sans passer par un interpréteur de commandes (aucun `shell=True`).

    Sous Windows, `shlex` en mode POSIX mange les antislashs d un chemin : la découpe y garde les
    guillemets, que l on retire ensuite d un mot entièrement entouré.
    """
    mots = shlex.split(commande, posix=os.name != "nt")
    if os.name == "nt":
        mots = [m[1:-1] if len(m) >= 2 and m[0] == m[-1] and m[0] in "\"'" else m for m in mots]
    return mots


def _dossier_de_traces() -> Path:
    dossier = Path(tempfile.mkdtemp(prefix="forge-tests-parcours-python-"))
    atexit.register(shutil.rmtree, dossier, True)
    _DOSSIERS.append(dossier)
    return dossier


def _type_d_erreur(sortie: str) -> str | None:
    """Le NOM du type d erreur qui clôt la sortie d erreur d un parcours, jamais son message (il
    peut citer une adresse ou un identifiant) ; None si la dernière ligne n en est pas une."""
    lignes = [ligne.strip() for ligne in (sortie or "").splitlines() if ligne.strip()]
    trouve = _TYPE_D_ERREUR.match(lignes[-1]) if lignes else None
    return trouve.group(0) if trouve else None


def jouer(cible: Path) -> Joue | None:
    """Joue la commande déclarée ; None quand le produit n en déclare aucune. Une fois par audit."""
    from forge_tests import execution

    commande = commande_declaree(cible)
    if not commande:
        return None
    cle = (str(cible), commande)
    if cle in _JOUES:
        return _JOUES[cle]
    joue = Joue(commande=commande)
    _JOUES[cle] = joue
    try:
        arguments = decouper(commande)
    except ValueError as erreur:
        arguments, joue.motif = [], (
            f"controles : {VARIABLE} illisible ({erreur}) — une commande, ses guillemets fermés"
        )
    if not arguments:
        joue.motif = joue.motif or f"controles : {VARIABLE} est vide"
        return joue
    dossier = _dossier_de_traces()
    delai, remede = execution._delai_regle(execution.ENV_DELAI_FRONT, execution.DELAI_FRONT_DEFAUT)
    environnement = {
        **os.environ,
        VARIABLE_DOSSIER: str(dossier),
        "PYTHONPATH": os.pathsep.join(
            [str(INJECTION), *filter(None, [os.environ.get("PYTHONPATH")])]
        ),
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    resultat = execution._run(
        arguments, banc=cible, domaine=DOMAINE, quoi="parcours Python", remede=remede,
        cwd=str(cible), timeout=delai, env=environnement,
    )
    if resultat is None:  # délai dépassé ou lancement impossible : `_run` a déjà déclaré pourquoi
        arret = "controles : parcours Python non abouti — " + execution.motif_indisponibilite(
            cible, DOMAINE, "lancement impossible"
        )
        joue.archives = trace_parcours.archives([dossier])
        if joue.archives:
            joue.notes.append(arret + " ; les contextes déjà fermés restent lus")
        else:
            joue.motif = arret
        return joue
    joue.code = resultat.returncode
    joue.archives = trace_parcours.archives([dossier])
    journal = dossier / "injection.log"
    if journal.is_file():
        lignes = journal.read_text(encoding="utf-8", errors="replace").splitlines()
        joue.notes.extend(f"controles : injection de trace — {ligne}" for ligne in lignes[:5])
    if joue.code != 0:
        type_erreur = _type_d_erreur(resultat.stderr or "")
        joue.notes.append(
            f"controles : le parcours Python s est terminé en échec (code {joue.code}"
            + (f", {type_erreur}" if type_erreur else "")
            + ") — les gestes joués avant l échec restent lus"
        )
    if not joue.archives:
        joue.motif = (
            f"controles : le parcours Python déclaré par {VARIABLE} n a écrit aucune trace "
            f"(code {joue.code}) — aucun contexte Playwright SYNCHRONE n a été ouvert "
            "(`new_context`, `new_page`), ou l interpréteur lancé ignore PYTHONPATH (`-I`, `-E`), "
            "ou Playwright manque à cet interpréteur ; voie manuelle : que le parcours écrive "
            "lui-même sa trace (`context.tracing.start/stop`) et la déclare par "
            "FORGE_TESTS_PARCOURS_TRACES"
        )
    return joue

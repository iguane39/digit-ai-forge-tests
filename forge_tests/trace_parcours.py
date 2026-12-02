"""Les gestes d un parcours, lus dans sa trace Playwright — TF-3015.

LE FAIT (Produit-82, 02/12/2026). 56 écrans étaient dits « jugés » par les oracles de rendu alors
qu aucun test n avait actionné leurs contrôles. Le lendemain, le porteur trouvait 3 défauts sur
l un d eux : une recherche qui laissait 45 lignes sur 45, un rôle qui ne se changeait pas depuis
la ligne, un consommé affiché en tokens au lieu d euros. Les tests suivaient les identifiants
d exigence, jamais les tâches de l utilisateur.

Ce module dit ce qu un parcours a RÉELLEMENT actionné, mesuré pendant qu il tournait : une trace
Playwright (`trace.zip`) porte, pour chaque geste (clic, saisie, sélection), l instantané du
document au moment du geste, où l élément visé est marqué par Playwright lui-même
(`__playwright_target__`). Rien n est déduit du code des tests.

Le format des instantanés est celui que Playwright 1.62 écrit (mesuré le 02/12/2026 sur une trace
réelle) : un nœud est un texte, un élément `[nom, attributs, ...enfants]`, ou une référence
`[[recul, rang]]` vers le nœud de rang `rang` (ordre suffixe, références exclues) de l instantané
situé `recul` instantanés plus tôt dans le MÊME cadre. Le document d un geste est reconstruit en
résolvant ces références ; ses scripts, styles et gestionnaires `on*` en sont retirés, pour qu il
se relise sans rien exécuter.

Un geste sans instantané marqué, ou un geste en échec, se COMPTE : il n est ni deviné ni jeté.
"""

from __future__ import annotations

import html
import json
import re
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

NON_JUGE = [
    "trace-parcours : le format des instantanés lu est celui de Playwright 1.62 (texte, élément, "
    "référence `[[recul, rang]]` par cadre) ; une version qui en changerait la forme rend ses "
    "gestes « sans instantané » au rapport, jamais rattachés au hasard",
    "trace-parcours : une trace dont les références franchissent deux fichiers `.trace` d une même "
    "archive (morceaux de traçage) n est résolue que fichier par fichier ; un nœud qu une "
    "référence ne retrouve pas manque au document reconstruit",
]

#: Méthode du protocole Playwright -> geste de l utilisateur qu elle joue. `hover`, `focus` ou
#: `selectText` ne sont pas des gestes sur la fonction d un contrôle : ils n actionnent rien.
GESTES: dict[str, str] = {
    "click": "clic",
    "dblclick": "clic",
    "tap": "clic",
    "dispatchEvent": "clic",
    "dragAndDrop": "clic",
    "fill": "saisie",
    "type": "saisie",
    "press": "saisie",
    "setInputFiles": "saisie",
    "selectOption": "sélection",
    "check": "sélection",
    "uncheck": "sélection",
}

CIBLE = "__playwright_target__"

# Ce que le document reconstruit ne doit ni charger ni exécuter. Le relevé des clés n a besoin
# que de la structure et des attributs ; un script rejoué réécrirait l instantané qu on lit.
_ECARTES = frozenset(
    {"SCRIPT", "NOSCRIPT", "STYLE", "LINK", "META", "BASE", "IFRAME", "FRAME", "OBJECT",
     "EMBED", "TEMPLATE"}
)
_VIDES = frozenset(
    {"AREA", "BASE", "BR", "COL", "EMBED", "HR", "IMG", "INPUT", "LINK", "META", "PARAM",
     "SOURCE", "TRACK", "WBR"}
)
_NOM_ATTRIBUT = re.compile(r"^[A-Za-z_:][-A-Za-z0-9_:.]*$")
_PROFONDEUR_MAX = 400
_URLS_ECARTEES = ("about:", "data:", "chrome-error:", "blob:")


def _est_reference(noeud: object) -> bool:
    return isinstance(noeud, list) and bool(noeud) and isinstance(noeud[0], list)


def _est_element(noeud: object) -> bool:
    return isinstance(noeud, list) and bool(noeud) and isinstance(noeud[0], str)


def _attributs_et_enfants(noeud: list) -> tuple[dict, list]:
    if len(noeud) > 1 and isinstance(noeud[1], dict):
        return noeud[1], noeud[2:]
    return {}, noeud[1:]


class _Cadre:
    """Les instantanés d un même cadre, dans l ordre de la trace : la base des références."""

    def __init__(self) -> None:
        self.instantanes: list[object] = []
        self._suffixes: dict[int, list] = {}

    def suffixe(self, rang: int) -> list:
        """Les nœuds SÉRIALISÉS de l instantané `rang`, en ordre suffixe (références exclues)."""
        if rang not in self._suffixes:
            noeuds: list = []
            pile: list[tuple[object, bool]] = [(self.instantanes[rang], False)]
            while pile:
                noeud, vu = pile.pop()
                if isinstance(noeud, str):
                    noeuds.append(noeud)
                elif _est_element(noeud):
                    if vu:
                        noeuds.append(noeud)
                    else:
                        pile.append((noeud, True))
                        _, enfants = _attributs_et_enfants(noeud)
                        pile.extend((enfant, False) for enfant in reversed(enfants))
            self._suffixes[rang] = noeuds
        return self._suffixes[rang]

    def html(self, rang: int) -> str:
        """Le document de l instantané `rang`, références résolues, sans rien d exécutable."""
        sortie: list[str] = ["<!doctype html>"]
        self._ecrire(self.instantanes[rang], rang, sortie, 0)
        return "".join(sortie)

    def _ecrire(self, noeud: object, rang: int, sortie: list[str], profondeur: int) -> None:
        if profondeur > _PROFONDEUR_MAX:
            return
        if _est_reference(noeud):
            try:
                recul, position = int(noeud[0][0]), int(noeud[0][1])
            except (TypeError, ValueError, IndexError):
                return
            origine = rang - recul
            if recul < 0 or origine < 0:
                return
            noeuds = self.suffixe(origine)
            if 0 <= position < len(noeuds):
                self._ecrire(noeuds[position], origine, sortie, profondeur + 1)
            return
        if isinstance(noeud, str):
            sortie.append(html.escape(noeud, quote=False))
            return
        if not _est_element(noeud):
            return
        nom = noeud[0]
        if nom.upper() in _ECARTES or not _NOM_ATTRIBUT.match(nom):
            return
        balise = nom.lower() if nom.isupper() else nom
        attributs, enfants = _attributs_et_enfants(noeud)
        morceaux = [f"<{balise}"]
        for cle, valeur in attributs.items():
            if cle == CIBLE:
                morceaux.append(f' {CIBLE}=""')
                continue
            if (
                cle.startswith("__playwright")
                or cle.lower().startswith("on")
                or not _NOM_ATTRIBUT.match(cle)
            ):
                continue
            morceaux.append(f' {cle}="{html.escape(str(valeur), quote=True)}"')
        sortie.append("".join(morceaux) + ">")
        if nom.upper() in _VIDES:
            return
        for enfant in enfants:
            self._ecrire(enfant, rang, sortie, profondeur + 1)
        sortie.append(f"</{balise}>")


@dataclass
class Geste:
    """Un geste d une étape de parcours, tel que la trace l a enregistré."""

    methode: str
    geste: str
    selecteur: str
    #: Adresse du cadre où l élément visé vivait au moment du geste ; vide sans instantané.
    url: str = ""
    #: Le cadre est-il celui de la page (et non une iframe) ?
    principal: bool = True
    #: Reconstruit le document du geste, élément visé marqué ; None sans instantané marqué.
    document: Callable[[], str | None] = field(default=lambda: None, repr=False)


@dataclass
class Parcours:
    """Ce qu une archive de trace dit d un parcours : ses écrans, ses gestes, ce qui manque."""

    source: str
    ecrans: list[str] = field(default_factory=list)
    gestes: list[Geste] = field(default_factory=list)
    sans_instantane: int = 0
    echoues: int = 0
    illisible: str | None = None


def _lire_fichier_trace(texte: str, parcours: Parcours) -> None:
    """Un fichier `.trace` (une ligne JSON par événement) : écrans et gestes de ce contexte."""
    cadres: dict[str, _Cadre] = {}
    # nom d instantané -> [(cadre, rang, url, principal, marqué)]
    par_nom: dict[str, list[tuple[_Cadre, int, str, bool, bool]]] = {}
    avant: list[dict] = []
    erreurs: set[str] = set()
    for ligne in texte.splitlines():
        if not ligne.strip():
            continue
        try:
            evenement = json.loads(ligne)
        except json.JSONDecodeError:
            continue
        if not isinstance(evenement, dict):
            continue
        genre = evenement.get("type")
        if genre == "frame-snapshot":
            instantane = evenement.get("snapshot") or {}
            cle = str(instantane.get("frameId") or "")
            cadre = cadres.setdefault(cle, _Cadre())
            cadre.instantanes.append(instantane.get("html"))
            url = str(instantane.get("frameUrl") or "")
            principal = bool(instantane.get("isMainFrame", True))
            par_nom.setdefault(str(instantane.get("snapshotName") or ""), []).append(
                (cadre, len(cadre.instantanes) - 1, url, principal, CIBLE in ligne)
            )
            if principal and url and not url.startswith(_URLS_ECARTEES) and (
                url not in parcours.ecrans
            ):
                parcours.ecrans.append(url)
        elif genre == "before":
            if str(evenement.get("method") or "") in GESTES:
                avant.append(evenement)
        elif genre == "after" and evenement.get("error"):
            erreurs.add(str(evenement.get("callId") or ""))
    for evenement in avant:
        appel = str(evenement.get("callId") or "")
        if appel in erreurs:
            parcours.echoues += 1
            continue
        methode = str(evenement.get("method"))
        params = evenement.get("params") or {}
        geste = Geste(
            methode=methode,
            geste=GESTES[methode],
            selecteur=str(params.get("selector") or params.get("source") or ""),
        )
        marque = next(
            (
                candidat
                for nom in (f"input@{appel}", f"after@{appel}", f"before@{appel}")
                for candidat in par_nom.get(nom, [])
                if candidat[4]
            ),
            None,
        )
        if marque is None:
            parcours.sans_instantane += 1
            parcours.gestes.append(geste)
            continue
        cadre, rang, url, principal, _ = marque
        geste.url, geste.principal = url, principal
        geste.document = lambda cadre=cadre, rang=rang: cadre.html(rang)
        parcours.gestes.append(geste)


def lire(chemin: Path) -> Parcours:
    """Le parcours qu une archive `trace.zip` enregistre. Une archive illisible le DIT."""
    parcours = Parcours(source=Path(chemin).name)
    try:
        with zipfile.ZipFile(chemin) as archive:
            noms = sorted(nom for nom in archive.namelist() if nom.endswith(".trace"))
            if not noms:
                parcours.illisible = "aucun fichier .trace dans l archive"
            for nom in noms:
                _lire_fichier_trace(archive.read(nom).decode("utf-8", "replace"), parcours)
    except (OSError, zipfile.BadZipFile) as erreur:
        parcours.illisible = f"archive illisible ({type(erreur).__name__})"
    return parcours


def archives(chemins: list[Path]) -> list[Path]:
    """Les archives de trace désignées : un fichier `.zip`, ou tous ceux d un dossier."""
    trouvees: list[Path] = []
    for chemin in chemins:
        candidats = sorted(chemin.rglob("*.zip")) if chemin.is_dir() else [chemin]
        for candidat in candidats:
            if not candidat.is_file() or candidat in trouvees:
                continue
            try:
                with zipfile.ZipFile(candidat) as archive:
                    if any(nom.endswith(".trace") for nom in archive.namelist()):
                        trouvees.append(candidat)
            except (OSError, zipfile.BadZipFile):
                continue
    return trouvees

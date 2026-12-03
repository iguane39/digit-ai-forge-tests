"""Adaptateur Rejeu — une recette qui consomme un état borné dans le temps se rejoue (TF-2438).

LE FAIT (12/11/2026). Le 10/11/2026 à 22:28 UTC, la recette d un produit sur sa base de recette a
rendu deux contrôles en échec (429 `budget_exceeded`) : la recette de 15:47 UTC avait consommé le
budget d un client de test (90 jetons sur 24 heures glissantes), et cette base garde son état d un
passage à l autre. La commande `make test` repart d une base vide : elle rendait PASS. Il a fallu
lire une recette rouge et la disculper, et le rejeu a été reporté au lendemain.

LA DÉCISION. « Une recette qui consomme un état borné dans le temps (budget, quota) crée son propre
état à chaque passage, ou déclare sa période de rejeu ; règle écrite au contrat de recette et cas
rouge (pilot et forge-tests). » La part du pilot est faite (`references/CONVENTION-RECETTES.md`,
oracle `oracle-recette-rejouable.mjs`, règles RJ1 et RJ2). Ce pan est la part de forge-tests : il
lit les recettes d un produit selon la même convention, et il rejoue.

Deux lectures, et elles ne jugent pas la même chose.

1. LA DÉCLARATION (statique, RJ1 et RJ2). Un fichier de recette qui nomme un état borné dans le
   temps (budget, quota, limite de débit, 429, fenêtre glissante, « par jour »…) porte une ligne
   `Rejeu : état créé à chaque passage` ou `Rejeu : période 24 h` (nombre et unité s, min, h, j) ;
   une ligne `Rejeu :` qui ne dit ni l un ni l autre est refusée. Le vocabulaire est celui de
   l oracle du pilot, recopié ici : cette forge ne lit aucun fichier du pilot.

2. LE SECOND PASSAGE (exécuté, le cas rouge). La déclaration ne se prouve pas en la lisant : « état
   créé à chaque passage » se prouve par un second passage sur la MÊME base. Le produit déclare la
   commande de sa recette par `FORGE_TESTS_REJEU_COMMANDE` ; le pan la joue DEUX FOIS de suite, sur
   la base que la commande vise (il n en crée ni n en vide aucune), et lit les deux codes de sortie.

   - passage 1 rouge : la recette est rouge avant tout rejeu, le second passage n est pas joué,
     FAIL ;
   - passage 1 vert, passage 2 vert : la recette se rejoue, l élément est exercé ;
   - passage 1 vert, passage 2 rouge : FAIL, la recette consomme un état qui persiste. Sauf quand
     tous les fichiers qui nomment un état borné déclarent une PÉRIODE de rejeu : le second
     passage tombe alors dans la période déclarée, il n est pas jugé, et le rapport le dit.
     Une déclaration « état créé à chaque passage » que le second passage contredit est un FAIL
     aussi : la déclaration était fausse.

Sans commande déclarée, seule la déclaration est lue, et le rapport dit que le second passage n a
pas été joué. Sans fichier de recette qui nomme un état borné et sans commande : SANS OBJET.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from forge_tests import classes, exclusions
from forge_tests.noyau import (
    DELAI_DEPASSE,
    Element,
    SortieAdaptateur,
    evaluer_surface,
)

NOM, PAN, SEUIL = "recette-rejouable", "rejeu", 1.0
VARIABLE = "FORGE_TESTS_REJEU_COMMANDE"
ENV_DELAI = "FORGE_TESTS_DELAI_REJEU_S"
DELAI_DEFAUT = 900
DOMAINE = "rejeu"
QUOI = "recette rejouée"
PROFONDEUR_MAX = 4
#: Fichiers cités au plus par message ; le compte entier se dit à côté.
PLAFOND_CITES = 5
ID_SECOND_PASSAGE = "rejeu:second-passage"

POUR_COUVRIR = (
    "déclarer dans chaque fichier de recette qui consomme un état borné dans le temps (budget, "
    "quota, limite de débit) soit `Rejeu : état créé à chaque passage`, soit `Rejeu : période "
    "24 h` ; et déclarer la commande de la recette dans FORGE_TESTS_REJEU_COMMANDE pour que le "
    "second passage sur la même base soit joué"
)

CHAPITRES = (
    {"code": "T12", "famille": "technique", "titre": "Recette rejouable",
     "decoupe": "element", "axe_cas": "unitaire"},
)

NON_JUGE = [
    "rejeu : le vocabulaire d un état borné dans le temps est celui de la convention du pilot "
    "(budget, quota, limite de débit, 429, fenêtre glissante, « par jour »…), recopié ici ; une "
    "recette qui consomme un état borné SANS ce vocabulaire n est pas vue par la lecture, et "
    "seul le second passage (commande déclarée) peut l accuser",
    "rejeu : seuls les fichiers de recette sont lus (test nommé comme tel, script de recette, "
    "Makefile, COMMANDES.md), sous les dossiers que l audit juge ; le code du produit n est pas "
    "une recette, ni un dossier ignoré par git ou hors périmètre",
    "rejeu : le second passage joue la commande déclarée telle quelle, deux fois, sur la base "
    "qu elle vise : l audit ne crée ni ne vide aucune base, et une commande qui écrit dans le "
    "produit le fait sous son propre nom (la lecture seule, G-1, ne peut pas être garantie sur "
    "ce chemin) ; une base qui garde son état au-delà de la durée du second passage (période "
    "déclarée plus longue que l audit) n est pas jugée",
    "rejeu : une période déclarée n est pas vérifiée contre l état réel de la base (quota "
    "effectif du produit) : le pan lit que la période est déclarée et chiffrée, pas qu elle "
    "est juste",
]

# Un fichier de recette : test nommé comme tel, script de recette, Makefile, ou document de
# commandes qui décrit la recette. Même convention que l oracle du pilot.
_EST_RECETTE = re.compile(
    r"(?:\.(?:test|spec)\.(?:mjs|cjs|js|ts)$|(?:^|[\\/])test_[^\\/]*\.py$|_test\.py$"
    r"|(?:^|[\\/])Makefile$|\.mk$|(?:^|[\\/])recette[^\\/]*\.(?:sh|mjs|py|md|ya?ml)$"
    r"|(?:^|[\\/])COMMANDES\.md$)",
    re.IGNORECASE,
)
# Volontairement étroit, comme chez le pilot : un faux positif oblige à écrire une ligne, un faux
# négatif laisse le défaut.
_ETAT_BORNE = re.compile(
    r"\bbudget(?:_exceeded)?\b|\bquotas?\b|\brate[ _-]?limit|\btoo many requests\b"
    r"|(?<![\d.])429(?![\d.])|\bfen[êe]tre glissante\b|\b\d+\s?h glissantes?\b|\bglissantes?\b"
    r"|\b(?:par|per)\s+(?:jour|heure|minute|mois|day|hour|minute|month)\b"
    r"|\bplafond\s+(?:journalier|horaire|mensuel)\b|\b(?:daily|hourly|monthly) (?:limit|cap)\b",
    re.IGNORECASE,
)
_DECLARATION = re.compile(r"^[\s#*>/\-|]*Rejeu\s*:\s*(.*)$", re.IGNORECASE | re.MULTILINE)
_CREE = re.compile(r"[ée]tat cr[ée]{2} [àa] chaque passage", re.IGNORECASE)
_PERIODE = re.compile(
    r"p[ée]riode\s*[:=]?\s*\d+(?:[.,]\d+)?\s*(?:s|min|h|j)\b", re.IGNORECASE
)

_JOUES: dict[tuple[str, str], Passages] = {}


# --- 1. La déclaration -------------------------------------------------------------------------
@dataclass
class Lecture:
    """Ce qu un fichier de recette dit d un état borné : le mot, et sa déclaration de rejeu."""

    fichier: str
    etat: str
    #: texte après `Rejeu :`, ou None quand la ligne manque
    declaration: str | None
    #: cree | periode | "" (absente ou ne disant rien)
    forme: str
    #: "" quand la déclaration est bien formée ; sinon RJ1 (absente) ou RJ2 (ne dit rien)
    regle: str
    message: str


def lire(fichier: str, texte: str) -> Lecture | None:
    """Lecture d un fichier de recette ; None quand il ne nomme aucun état borné."""
    nomme = _ETAT_BORNE.search(texte)
    if nomme is None:
        return None
    ligne = _DECLARATION.search(texte)
    if ligne is None:
        return Lecture(fichier, nomme[0], None, "", "RJ1", (
            f"le fichier de recette nomme un état borné dans le temps (« {nomme[0]} ») sans "
            "déclarer son rejeu : ajouter la ligne « Rejeu : état créé à chaque passage » (un "
            "client, un compte ou un jeton neuf à chaque passage) ou « Rejeu : période 24 h » (le "
            "temps avant lequel un second passage sur la même base n'est pas jugé)"
        ))
    dit = ligne.group(1).strip()
    if _CREE.match(dit):
        return Lecture(
            fichier, nomme[0], dit, "cree", "", f"état créé à chaque passage ({dit[:60]})"
        )
    if _PERIODE.match(dit):
        return Lecture(fichier, nomme[0], dit, "periode", "", f"période déclarée ({dit[:60]})")
    return Lecture(fichier, nomme[0], dit, "", "RJ2", (
        f"la ligne « Rejeu : {dit[:60]} » ne dit ni « état créé à chaque passage » ni une période "
        "chiffrée (nombre et unité s, min, h ou j)"
    ))


def recettes(cible: Path) -> list[Path]:
    """Les fichiers de recette sous la racine, ordre fixe, hors dossiers que l audit ne juge pas."""
    trouves: list[Path] = []
    racine = Path(cible)
    for dossier, sous, fichiers in os.walk(racine):
        courant = Path(dossier)
        profondeur = len(courant.relative_to(racine).parts)
        sous[:] = sorted(
            d for d in sous
            if not exclusions.dossier_exclu(d)
            and d not in {".git", ".venv", "venv", "bin", "obj", "__pycache__", "coverage", "old"}
            and not exclusions.ignore_par_git(courant / d, racine)
            and profondeur < PROFONDEUR_MAX
        )
        trouves.extend(courant / f for f in sorted(fichiers) if _EST_RECETTE.search(f))
    return trouves


def declarations(cible: Path) -> list[Lecture]:
    """Les fichiers de recette qui nomment un état borné, avec leur déclaration."""
    lues: list[Lecture] = []
    for chemin in recettes(cible):
        try:
            texte = chemin.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lecture = lire(chemin.relative_to(cible).as_posix(), texte)
        if lecture is not None:
            lues.append(lecture)
    return lues


# --- 2. Le second passage ----------------------------------------------------------------------
@dataclass
class Passages:
    """Ce que la commande déclarée a laissé en deux passages sur la même base."""

    commande: str
    #: rejouable | premier_rouge | second_rouge | illisible | delai_depasse | non_lancee
    statut: str = "non_lancee"
    codes: list[int] = field(default_factory=list)
    motif: str = ""
    queue: str = ""
    depasse: dict | None = None


def commande_declaree(cible: Path) -> str:
    """La commande de recette que le produit déclare (contrat du projet chargé), ou vide."""
    from forge_tests.authentification import charger_env

    charger_env(cible)
    return (os.environ.get(VARIABLE) or "").strip()


def _queue(sortie: str) -> str:
    lignes = [ligne.strip() for ligne in (sortie or "").splitlines() if ligne.strip()]
    return " | ".join(lignes[-3:])[:300]


def jouer(cible: Path, commande: str) -> Passages:
    """Joue la commande deux fois de suite, sans rien toucher à la base. Une fois par audit."""
    from forge_tests import execution
    from forge_tests.parcours_python import decouper

    cle = (str(cible), commande)
    if cle in _JOUES:
        return _JOUES[cle]
    passages = Passages(commande=commande)
    _JOUES[cle] = passages
    try:
        arguments = decouper(commande)
    except ValueError as erreur:
        passages.statut, passages.motif = "illisible", (
            f"{VARIABLE} illisible ({erreur}) — une commande, ses guillemets fermés"
        )
        return passages
    if not arguments:
        passages.statut, passages.motif = "illisible", f"{VARIABLE} est vide"
        return passages
    execution._DEPASSEMENTS.pop((str(cible), QUOI), None)  # noqa: SLF001
    delai, remede = execution._delai_regle(ENV_DELAI, DELAI_DEFAUT)  # noqa: SLF001
    environnement = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    for rang in (1, 2):
        lance = execution._run(  # noqa: SLF001 — même exécuteur que les autres suites
            arguments, banc=cible, domaine=DOMAINE, quoi=QUOI, remede=remede,
            cwd=str(cible), timeout=delai, env=environnement,
        )
        if lance is None:
            depasse = execution._DEPASSEMENTS.get((str(cible), QUOI))  # noqa: SLF001
            if depasse is not None:
                passages.statut, passages.depasse = "delai_depasse", depasse
            else:
                passages.statut = "non_lancee"
                passages.motif = execution.motif_indisponibilite(
                    cible, DOMAINE, "lancement impossible"
                )
            return passages
        passages.codes.append(lance.returncode)
        passages.queue = _queue(f"{lance.stdout or ''}\n{lance.stderr or ''}")
        if lance.returncode != 0:
            passages.statut = "premier_rouge" if rang == 1 else "second_rouge"
            return passages
    passages.statut = "rejouable"
    return passages


def oublier(cible: Path | str | None = None) -> None:
    """Efface la mémoire d un audit (une cible, ou toutes)."""
    for cle in [c for c in _JOUES if cible is None or c[0] == str(cible)]:
        del _JOUES[cle]


# --- Le verdict ------------------------------------------------------------------------------
def _cites(fichiers: list[str]) -> str:
    plus = len(fichiers) - PLAFOND_CITES
    reste = f" … et {plus} autre(s)" if plus > 0 else ""
    return ", ".join(fichiers[:PLAFOND_CITES]) + reste


def _contredit(lues: list[Lecture], passages: Passages) -> str:
    """Pourquoi un second passage rouge accuse la recette, au vu des déclarations des fichiers."""
    cree = [lec.fichier for lec in lues if lec.forme == "cree"]
    nus = [lec.fichier for lec in lues if lec.regle]
    base = (
        f"la recette `{passages.commande}` est VERTE au premier passage (code {passages.codes[0]}) "
        f"et ROUGE au second sur la même base (code {passages.codes[1]}) : elle consomme un état "
        "qui persiste d un passage à l autre. Fin de trace du second passage : "
        f"{passages.queue or 'vide'}"
    )
    if cree:
        return base + (
            f" — la déclaration « Rejeu : état créé à chaque passage » de {_cites(cree)} est "
            "CONTREDITE par ce second passage : la recette ne crée pas son état à chaque passage, "
            "ou pas tout son état"
        )
    if nus:
        return base + (
            f" — {_cites(nus)} nomme un état borné sans déclarer son rejeu : créer l état à "
            "chaque passage, ou déclarer « Rejeu : période 24 h »"
        )
    return base + (
        " — aucun fichier de recette ne nomme d état borné avec le vocabulaire de la convention : "
        "créer l état consommé à chaque passage (client, compte ou jeton neuf), ou déclarer « "
        "Rejeu : période 24 h » dans le fichier de recette"
    )


def analyser(cible: Path) -> SortieAdaptateur:
    cible = Path(cible)
    commande = commande_declaree(cible)
    fichiers = recettes(cible)
    lues = declarations(cible)
    notes: list[str] = [
        f"rejeu : {len(fichiers)} fichier(s) de recette lu(s), {len(lues)} nomme(nt) un état "
        "borné dans le temps"
    ]
    if not commande:
        notes.append(
            f"rejeu : second passage NON joué — aucune commande de recette déclarée ({VARIABLE}) ; "
            "seule la déclaration est lue"
        )
    if not lues and not commande:
        motif = (
            f"{len(fichiers)} fichier(s) de recette lu(s), aucun ne nomme d état borné dans le "
            "temps (budget, quota, limite de débit, 429, fenêtre glissante…) : rien à déclarer"
            if fichiers else
            "aucun fichier de recette (test, Makefile, script de recette, COMMANDES.md) sous la "
            "racine : rien à déclarer"
        )
        return evaluer_surface(
            NOM, PAN, str(cible), [], set(), SEUIL, [*NON_JUGE, *notes[:-1]], sans_objet=motif
        )

    elements: list[Element] = []
    exerces: set[str] = set()
    remplace: dict[str, tuple[str, str]] = {}
    passages: Passages | None = None
    for lecture in lues:
        identifiant = f"rejeu:{lecture.fichier}"
        elements.append(Element(
            identifiant, PAN, f"recette `{lecture.fichier}` (état borné « {lecture.etat} »)",
            str(cible / lecture.fichier), "produit",
        ))
        if lecture.regle:
            remplace[identifiant] = (
                classes.RECETTE_NON_REJOUABLE, f"[{lecture.regle}] {lecture.message}"
            )
        else:
            exerces.add(identifiant)

    if commande:
        passages = jouer(cible, commande)
        if passages.statut == "delai_depasse":
            depasse = passages.depasse or {}
            delai = int(depasse.get("delai") or DELAI_DEFAUT)
            duree = float(depasse.get("duree") or 0)
            return SortieAdaptateur(NOM, PAN, str(cible), DELAI_DEPASSE, non_juge=[
                *NON_JUGE, *notes,
                f"{DELAI_DEPASSE} : la recette déclarée a été interrompue à {duree:.0f} s (délai "
                f"{delai} s) — régler {ENV_DELAI} (secondes) dans `<projet>/.env.forge-tests`, par "
                f"exemple {ENV_DELAI}={2 * delai}. Ce n est ni une recette rouge ni un rejeu "
                "refusé : le second passage n est pas jugé",
            ])
        periodes = bool(lues) and all(lec.forme == "periode" for lec in lues)
        libelle = f"second passage de `{commande}` sur la même base"
        if passages.statut == "second_rouge" and periodes:
            notes.append(
                f"rejeu : second passage ROUGE (code {passages.codes[1]}) non jugé — tous les "
                f"fichiers qui nomment un état borné ({_cites([lec.fichier for lec in lues])}) "
                "déclarent une période de rejeu : un second passage dans la période n est pas "
                f"jugé. Fin de trace : {passages.queue or 'vide'}"
            )
        else:
            elements.append(Element(
                ID_SECOND_PASSAGE, PAN, libelle, str(cible), "produit"
            ))
            if passages.statut == "rejouable":
                exerces.add(ID_SECOND_PASSAGE)
            elif passages.statut == "second_rouge":
                remplace[ID_SECOND_PASSAGE] = (
                    classes.RECETTE_NON_REJOUABLE, f"{libelle} : {_contredit(lues, passages)}"
                )
            elif passages.statut == "premier_rouge":
                remplace[ID_SECOND_PASSAGE] = (
                    classes.SUITE_ROUGE,
                    f"{libelle} : jamais joué — la recette `{commande}` est ROUGE dès son premier "
                    f"passage (code {passages.codes[0]}), le rejeu n est pas jugé. Fin de trace : "
                    f"{passages.queue or 'vide'}",
                )
            else:
                remplace[ID_SECOND_PASSAGE] = (
                    classes.ELEMENT_NON_EXERCE,
                    f"{libelle} : jamais joué — {passages.motif}",
                )

    sortie = evaluer_surface(NOM, PAN, str(cible), elements, exerces, SEUIL, [*NON_JUGE, *notes])
    for finding in sortie.findings:
        if finding.id in remplace:
            finding.classe, finding.message = remplace[finding.id]
    if sortie.surface is not None:
        sortie.surface.update({
            "fichiers_de_recette": len(fichiers),
            "etats_bornes": [
                {"fichier": lec.fichier, "etat": lec.etat, "forme": lec.forme or "non_declaree",
                 "regle": lec.regle}
                for lec in lues
            ],
            "second_passage": (
                {"commande": commande, "statut": passages.statut, "codes": passages.codes}
                if passages is not None else None
            ),
        })
    return sortie

"""Adaptateur .NET — `dotnet test` joué sur le back d un produit reconnu à ses manifestes (TF-2222).

LE FAIT (Produit-81, retour du 05/11/2026). Un back .NET rangé dans `BACK/` : forge-tests cherchait
un `.venv`, rendait PARTIEL et ne jouait rien. Le 06/11/2026 (f924b20), le back .NET se reconnaît
à ses `*.csproj` ; ce pan livre le reste de la décision de TF-2222 : la suite du back est JOUÉE.

Détection. Un projet porte un back .NET quand il a un `*.csproj` ou un `*.sln` / `*.slnx`
(profondeur 3, hors `bin`, `obj` et dépendances, comme `disposition.manifestes_dotnet`). Une suite
se joue quand un projet de test existe : `Microsoft.NET.Test.Sdk`, `MSTest.Sdk`, `xunit.v3` ou
`<IsTestProject>true` dans son `*.csproj`. Une solution du niveau le moins profond, quand il y en a
une, est jouée en un appel (elle rassemble ses projets) ; sinon chaque projet de test l est.

Lecture du résultat. `dotnet test` est joué avec le rapporteur TRX, hors du projet (G-1) : les
sorties de build vont sous `--artifacts-path` quand le SDK le permet (8 et plus), les résultats
sous un dossier jetable. Le code de sortie ne suffit pas : `dotnet test` rend 0 quand AUCUN test
n est découvert (même défaut que TF-0605 chez Playwright) et 1 quand un assemblage de test ne peut
pas être chargé (stratégie de contrôle d application du poste : Smart App Control, mesuré le
03/12/2026 sur un poste Windows, bloque par intermittence les assemblages neufs). Le TRX dit
combien de tests ont VRAIMENT tourné :

  - au moins un test exécuté, un rouge : FAIL, un constat `suite-rouge:<projet>::<test>` par test ;
  - au moins un test exécuté sur chaque cible, aucun rouge : PASS ;
  - aucun test exécuté, un obstacle d ENVIRONNEMENT lu dans la trace (assemblage bloqué, NuGet
    injoignable, SDK épinglé absent, démon de conteneurs) : SKIP qui le nomme, jamais FAIL ;
  - aucun test exécuté, code 0 : SKIP « aucun test découvert », jamais PASS ;
  - aucun test exécuté, code non nul sans obstacle (erreur de compilation) : FAIL, la suite est
    cassée ;
  - `dotnet` absent du poste (`dotnet --version` ne rend pas de version) : SKIP motivé, jamais PASS.

Dossier des artefacts : `FORGE_TESTS_DOTNET_ARTEFACTS` désigne le dossier parent des sorties de
build (défaut : le dossier temporaire du poste). Utile quand une stratégie de contrôle d application
n autorise le chargement d un assemblage que sous certains dossiers.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from forge_tests import classes, disposition, execution
from forge_tests.noyau import (
    DELAI_DEPASSE,
    Essai,
    Finding,
    SortieAdaptateur,
    evaluer_surface,
)
from forge_tests.risque import coter

NOM, PAN, SEUIL = "dotnet-test", "dotnet", 1.0
DOMAINE = "dotnet"
QUOI = "suite dotnet test"
ENV_DELAI = "FORGE_TESTS_DELAI_DOTNET_S"
DELAI_DEFAUT = 900
ENV_ARTEFACTS = "FORGE_TESTS_DOTNET_ARTEFACTS"
#: `--artifacts-path` apparaît avec le SDK 8 ; avant, la sortie de build reste dans le projet.
SDK_ARTEFACTS_HORS_PROJET = 8
#: Au-delà, le rapport le dit : les autres tests rouges sont dans la trace de `dotnet test`.
PLAFOND_ROUGES = execution.PLAFOND_TESTS_ROUGES

POUR_COUVRIR = (
    "installer le SDK .NET sur le poste d audit (`dotnet --version` doit rendre une version) et "
    "porter au back un projet de test (`Microsoft.NET.Test.Sdk`, `MSTest.Sdk` ou `xunit.v3` dans "
    "son `*.csproj`) que `dotnet test` découvre"
)

CHAPITRES = (
    {"code": "T11", "famille": "technique", "titre": "Back .NET",
     "decoupe": "element", "axe_cas": "unitaire"},
)

NON_JUGE = [
    "dotnet : « exercé » veut dire qu au moins un test a VRAIMENT tourné sur la cible "
    "(`dotnet test`, rapport TRX) ; la couverture de code n est pas mesurée (ni coverlet, ni "
    "mutation) : un test qui passe n est pas un test qui asserte",
    "dotnet : les pans qui mesurent un back Python (api, data, migrations, batch, fichiers, "
    "mutation, back) ne mesurent pas un back .NET ; seule la suite `dotnet test` du back est "
    "jouée ici",
    "dotnet : un projet de test se reconnaît à son `*.csproj` (`Microsoft.NET.Test.Sdk`, "
    "`MSTest.Sdk`, `xunit.v3`, `IsTestProject`), jusqu à la profondeur 3 ; un projet de test "
    "rangé plus bas, ou qu une solution seule désigne, n est pas vu",
    "dotnet : le projet est construit par `dotnet test` avec `--artifacts-path` hors de l arbre "
    "quand le SDK est en version 8 ou plus (G-1) ; avec un SDK plus ancien la sortie de build "
    "(`bin`, `obj`) se dépose dans le projet audité, et le motif le dit",
]

_PROJET_DE_TEST = re.compile(
    r"Microsoft\.NET\.Test\.Sdk|MSTest\.Sdk|xunit\.v3|<IsTestProject>\s*true", re.IGNORECASE
)
# Obstacles d ENVIRONNEMENT, lus dans la trace d un `dotnet test` qui n a exécuté aucun test. Les
# formes sont celles que le SDK et l hôte Windows rendent, en français comme en anglais.
_ASSEMBLAGE_BLOQUE = re.compile(
    r"0x800711C7|contr[ôo]le d.application|application control", re.IGNORECASE
)
_NUGET_INJOIGNABLE = re.compile(
    r"\bNU1301\b|\bNU110[0-2]\b|Unable to load the service index|impossible de charger l.index",
    re.IGNORECASE,
)
_SDK_ABSENT = re.compile(
    r"global\.json|compatible \.NET SDK|No \.NET SDKs were found|SDK \.NET compatible",
    re.IGNORECASE,
)

_JOUES: dict[str, Joue] = {}


# --- Détection --------------------------------------------------------------------------------
def projets_de_test(cible: Path) -> list[Path]:
    """Les `*.csproj` qui déclarent une suite de test."""
    trouves: list[Path] = []
    for csproj in disposition.manifestes_dotnet(cible):
        try:
            texte = csproj.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _PROJET_DE_TEST.search(texte):
            trouves.append(csproj)
    return trouves


def cibles(cible: Path) -> list[Path]:
    """Ce que `dotnet test` reçoit. Vide quand le projet n a aucun projet de test.

    Les solutions du niveau le moins profond, s il y en a (une solution rassemble ses projets, et
    `dotnet test` sur un dossier qui en porte plusieurs est refusé) ; sinon chaque projet de test.
    """
    tests = projets_de_test(cible)
    if not tests:
        return []
    solutions = disposition.solutions_dotnet(cible)
    if solutions:
        niveau = min(len(s.relative_to(cible).parts) for s in solutions)
        return [s for s in solutions if len(s.relative_to(cible).parts) == niveau]
    return tests


def sans_objet(cible: Path) -> str | None:
    """PREUVE d absence de back .NET : ni `*.csproj`, ni `*.sln`, ni `*.slnx` sous la racine."""
    if disposition.manifestes_dotnet(cible) or disposition.solutions_dotnet(cible):
        return None
    return (
        "aucun `*.csproj`, `*.sln` ni `*.slnx` sous la racine (profondeur 3) : ce projet n a pas "
        "de back .NET"
    )


def _rel(chemin: Path, cible: Path) -> str:
    try:
        return chemin.relative_to(cible).as_posix()
    except ValueError:
        return chemin.as_posix()


# --- Le poste -----------------------------------------------------------------------------------
def sonde_dotnet() -> tuple[str | None, str, str]:
    """(chemin de `dotnet`, version du SDK, motif d absence). Le motif est vide quand `dotnet`
    répond ; sinon le chemin est None. `dotnet --version` est la preuve : un `dotnet` présent
    sans SDK (hôte seul) la refuse."""
    chemin = shutil.which("dotnet")
    if chemin is None:
        return None, "", "`dotnet` est introuvable dans le PATH de ce poste"
    try:
        r = subprocess.run(  # noqa: S603 — commande construite ici
            [chemin, "--version"], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60, cwd=tempfile.gettempdir(),
        )
    except (OSError, subprocess.TimeoutExpired) as erreur:
        return None, "", f"`dotnet --version` ne rend pas ({type(erreur).__name__})"
    lignes = [ligne.strip() for ligne in (r.stdout or "").splitlines() if ligne.strip()]
    version = lignes[-1] if lignes else ""
    if r.returncode != 0 or not re.match(r"\d+\.\d+", version):
        tete = " | ".join(
            ligne.strip() for ligne in f"{r.stdout}\n{r.stderr}".splitlines() if ligne.strip()
        )[:200]
        return None, "", (
            f"`dotnet --version` ne rend pas de version (code {r.returncode}) : aucun SDK .NET "
            f"n est installé ou utilisable — {tete}"
        )
    return chemin, version, ""


def _majeure(version: str) -> int:
    trouve = re.match(r"(\d+)\.", version)
    return int(trouve.group(1)) if trouve else 0


# --- Lecture du rapport TRX ---------------------------------------------------------------------
def lire_trx(contenu: bytes, defaut: str) -> tuple[list[Essai], dict[str, int], list[str]]:
    """(essais, compteurs du rapport, textes d erreur ou d avertissement de l exécution).

    Un `UnitTestResult` devient un essai : `Passed` passant, `NotExecuted` non exécuté, tout autre
    résultat (`Failed`, `Timeout`, `Aborted`, `Error`…) non passant, avec le premier message de
    l erreur. Le projet de l essai est celui de l assemblage de son `TestMethod` (`defaut` si le
    rapport ne le dit pas). Un XML illisible lève `ET.ParseError`.
    """
    racine = ET.fromstring(contenu)  # noqa: S314 — produit par dotnet à l instant
    assemblage: dict[str, str] = {}
    for definition in racine.iterfind(".//{*}UnitTest"):
        methode = definition.find("{*}TestMethod")
        if methode is not None:
            brut = (methode.get("codeBase") or "").replace("\\", "/")
            assemblage[definition.get("id") or ""] = Path(brut).stem or defaut
    essais: list[Essai] = []
    for resultat in racine.iterfind(".//{*}UnitTestResult"):
        nom = resultat.get("testName") or "?"
        identifiant = f"{assemblage.get(resultat.get('testId') or '', defaut)}::{nom}"
        issue = resultat.get("outcome") or ""
        if issue == "Passed":
            essais.append(Essai(id=identifiant, pan=PAN, verdict="passant"))
        elif issue == "NotExecuted":
            essais.append(Essai(
                id=identifiant, pan=PAN, verdict="non_execute", pourquoi="test ignoré (NotExecuted)"
            ))
        else:
            message = resultat.find(".//{*}ErrorInfo/{*}Message")
            texte = (message.text or "").strip() if message is not None else ""
            premiere = texte.splitlines()[0][:200] if texte else f"résultat {issue or 'inconnu'}"
            essais.append(Essai(
                id=identifiant, pan=PAN, verdict="non_passant", pourquoi=premiere,
                details=texte or None,
            ))
    compteurs: dict[str, int] = {}
    bloc = racine.find(".//{*}Counters")
    if bloc is not None:
        for cle, valeur in bloc.attrib.items():
            if valeur.isdigit():
                compteurs[cle] = int(valeur)
    textes = [
        (info.findtext("{*}Text") or "").strip()
        for info in racine.iterfind(".//{*}RunInfo")
        if info.get("outcome") in ("Error", "Warning")
    ]
    return essais, compteurs, [t for t in textes if t]


# --- Le jeu -------------------------------------------------------------------------------------
@dataclass
class Cible:
    """Ce qu un appel de `dotnet test` a laissé sur une cible (une solution ou un projet)."""

    chemin: Path
    #: joue | aucun_test | obstacle | echec_entier
    statut: str
    code: int | None = None
    essais: list[Essai] = field(default_factory=list)
    obstacle: str = ""
    queue: str = ""


@dataclass
class Joue:
    """L ensemble des appels d un audit. `statut` : joue | dotnet_absent | delai_depasse."""

    statut: str
    version: str = ""
    motif: str = ""
    cibles: list[Cible] = field(default_factory=list)
    depasse: dict | None = None
    artefacts_hors_projet: bool = True


def _queue(texte: str) -> str:
    lignes = [ligne.strip() for ligne in texte.splitlines() if ligne.strip()]
    erreurs = [ligne for ligne in lignes if re.search(r"\berror\b", ligne, re.IGNORECASE)]
    return " | ".join(erreurs[:3] or lignes[-3:])[:400]


def _obstacle(trace: str) -> str:
    """L obstacle d environnement que la trace d un `dotnet test` SANS test exécuté nomme, ou ''."""
    if _ASSEMBLAGE_BLOQUE.search(trace):
        return (
            "une stratégie de contrôle d application du poste (Smart App Control, AppLocker ou "
            "WDAC) bloque le chargement de l assemblage de test (0x800711C7) : aucun test n a "
            "tourné. Le blocage d un assemblage neuf est intermittent sous Smart App Control "
            "(constaté le 03/12/2026 : le même projet, tour à tour exécuté et refusé) ; sinon "
            "désigner par "
            f"{ENV_ARTEFACTS} un dossier où la stratégie autorise les assemblages construits"
        )
    if _NUGET_INJOIGNABLE.search(trace):
        return (
            "la restauration NuGet est impossible (source injoignable ou paquet absent du cache) : "
            "le projet n a pas été construit, aucun test n a tourné"
        )
    if _SDK_ABSENT.search(trace):
        return (
            "le SDK .NET que le projet demande (`global.json`) n est pas installé : aucun test n a "
            "tourné"
        )
    preuve = execution.prealable_conteneur(trace)
    if preuve is not None:
        return (
            "le démon de conteneurs est injoignable (la suite monte sa base par conteneur) : "
            f"aucun test n a tourné — {preuve}"
        )
    return ""


def _jouer_cible(
    dotnet: str, version: str, cible: Path, chemin: Path, delai: int, remede: str
) -> Cible | None:
    """Joue `dotnet test` sur une cible. None : délai dépassé ou lancement impossible (déclaré
    par `execution._run`)."""
    parent = (os.environ.get(ENV_ARTEFACTS) or "").strip() or None
    if parent is not None:
        Path(parent).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="forge-tests-dotnet-", dir=parent) as temporaire:
        resultats = Path(temporaire) / "resultats"
        commande = [
            dotnet, "test", str(chemin), "--nologo", "--logger", "trx",
            "--results-directory", str(resultats),
            # Aucun serveur de compilation ne reste vivant derrière l audit.
            "-p:UseSharedCompilation=false",
        ]
        if _majeure(version) >= SDK_ARTEFACTS_HORS_PROJET:
            commande += ["--artifacts-path", str(Path(temporaire) / "artefacts")]
        environnement = {
            **os.environ,
            "DOTNET_NOLOGO": "1",
            "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
            "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1",
            "MSBUILDDISABLENODEREUSE": "1",
        }
        lance = execution._run(  # noqa: SLF001 — même exécuteur que les autres suites
            commande, banc=cible, domaine=DOMAINE, quoi=QUOI, remede=remede,
            cwd=str(chemin.parent), timeout=delai, env=environnement,
        )
        if lance is None:
            return None
        trace = f"{lance.stdout or ''}\n{lance.stderr or ''}"
        essais: list[Essai] = []
        textes: list[str] = []
        for fichier in sorted(resultats.glob("*.trx")) if resultats.is_dir() else []:
            try:
                nouveaux, _compteurs, avis = lire_trx(fichier.read_bytes(), chemin.stem)
            except ET.ParseError:
                continue
            essais.extend(nouveaux)
            textes.extend(avis)
        tournes = [e for e in essais if e.verdict != "non_execute"]
        base = Cible(chemin=chemin, statut="aucun_test", code=lance.returncode, essais=essais,
                     queue=_queue(trace))
        if tournes:
            base.statut = "joue"
            return base
        obstacle = _obstacle(trace + "\n" + "\n".join(textes))
        if obstacle:
            base.statut, base.obstacle = "obstacle", obstacle
        elif lance.returncode != 0:
            base.statut = "echec_entier"
        return base


def jouer(cible: Path) -> Joue:
    """Joue `dotnet test` une fois par audit et par projet (mémorisé)."""
    cle = str(cible)
    if cle in _JOUES:
        return _JOUES[cle]
    execution._contrat_projet(cible)  # noqa: SLF001 — contrat `.env.forge-tests` du projet
    execution._DEPASSEMENTS.pop((cle, QUOI), None)  # noqa: SLF001
    dotnet, version, motif = sonde_dotnet()
    if dotnet is None:
        joue = Joue(statut="dotnet_absent", motif=motif)
        _JOUES[cle] = joue
        return joue
    delai, remede = execution._delai_regle(ENV_DELAI, DELAI_DEFAUT)  # noqa: SLF001
    joue = Joue(statut="joue", version=version,
                artefacts_hors_projet=_majeure(version) >= SDK_ARTEFACTS_HORS_PROJET)
    for chemin in cibles(cible):
        fait = _jouer_cible(dotnet, version, cible, chemin, delai, remede)
        if fait is None:
            depasse = execution._DEPASSEMENTS.get((cle, QUOI))  # noqa: SLF001
            if depasse is not None:
                joue.statut, joue.depasse = "delai_depasse", depasse
                joue.motif = f"délai de {depasse['delai']} s dépassé sur {_rel(chemin, cible)}"
                break
            fait = Cible(
                chemin=chemin, statut="obstacle",
                obstacle=execution.motif_indisponibilite(cible, DOMAINE, "lancement impossible"),
            )
        joue.cibles.append(fait)
    _JOUES[cle] = joue
    return joue


def oublier(cible: Path | str | None = None) -> None:
    """Efface la mémoire d un audit (une cible, ou toutes)."""
    if cible is None:
        _JOUES.clear()
    else:
        _JOUES.pop(str(cible), None)


def essais_de_la_cible(cible: Path | str) -> list[Essai] | None:
    """Les essais de `dotnet test` déjà joués par cet audit, ou None. Ne lance jamais rien : un
    audit restreint à d autres pans ne joue pas `dotnet test` pour les lire."""
    joue = _JOUES.get(str(cible))
    if joue is None or joue.statut != "joue":
        return None
    return [e for c in joue.cibles for e in c.essais] or None


# --- Le verdict -----------------------------------------------------------------------------------
def _skip(cible: Path, notes: list[str], motif: str) -> SortieAdaptateur:
    return SortieAdaptateur(NOM, PAN, str(cible), "SKIP", non_juge=[*NON_JUGE, *notes, motif])


def analyser(cible: Path) -> SortieAdaptateur:
    # La preuve d absence se lit AVANT toute exécution : sans `*.csproj` ni `*.sln`, ce projet n a
    # pas de back .NET, et ce n est pas un manque.
    motif_sans_objet = sans_objet(cible)
    if motif_sans_objet:
        return evaluer_surface(
            NOM, PAN, str(cible), [], set(), SEUIL, NON_JUGE, sans_objet=motif_sans_objet
        )
    manifestes = disposition.manifestes_dotnet(cible)
    reconnu = (
        f"back .NET reconnu ({len(manifestes)} projet(s) `.csproj`, "
        f"{len(disposition.solutions_dotnet(cible))} solution(s))"
    )
    a_jouer = cibles(cible)
    if not a_jouer:
        return _skip(cible, [], (
            f"dotnet : {reconnu}, mais aucun projet de test (`Microsoft.NET.Test.Sdk`, "
            "`MSTest.Sdk`, `xunit.v3` ou `IsTestProject` dans un `*.csproj`) : `dotnet test` n a "
            "rien à jouer, le code de ce back n est PAS couvert"
        ))
    if os.environ.get("FORGE_TESTS_SANS_EXECUTION") == "1":
        return _skip(cible, [], (
            f"dotnet : {reconnu} ; exécution désactivée par FORGE_TESTS_SANS_EXECUTION=1 : "
            "`dotnet test` n est pas joué"
        ))
    joue = jouer(cible)
    noms = ", ".join(_rel(c, cible) for c in a_jouer)
    if joue.statut == "dotnet_absent":
        return _skip(cible, [], (
            f"dotnet : {execution.PREALABLE_ABSENT} — {joue.motif} ; {reconnu}, {len(a_jouer)} "
            f"cible(s) de test ({noms}) NON jouée(s) : installer le SDK .NET puis rejouer. Ce "
            "n est ni un échec du produit ni un succès : le back n est pas mesuré"
        ))
    if joue.statut == "delai_depasse":
        depasse = joue.depasse or {}
        delai, duree = int(depasse.get("delai") or DELAI_DEFAUT), float(depasse.get("duree") or 0)
        return SortieAdaptateur(NOM, PAN, str(cible), DELAI_DEPASSE, non_juge=[
            *NON_JUGE,
            f"{DELAI_DEPASSE} : `dotnet test` interrompu à {duree:.0f} s (délai {delai} s) — "
            f"régler {ENV_DELAI} (secondes) dans `<projet>/.env.forge-tests`, par exemple "
            f"{ENV_DELAI}={2 * delai} (le double du délai atteint ; la durée réelle est inconnue, "
            "supérieure à celle-là). Ce n est ni une suite rouge ni une mesure impossible : le "
            "back .NET n est pas mesuré",
        ])
    return conclure(cible, joue, reconnu)


def conclure(cible: Path, joue: Joue, reconnu: str) -> SortieAdaptateur:
    """Chaque cible jouée est un élément : exercé quand un test a VRAIMENT tourné."""
    findings: list[Finding] = []
    notes: list[str] = [f"dotnet : {reconnu} ; SDK {joue.version}"]
    if not joue.artefacts_hors_projet:
        notes.append(
            f"dotnet : SDK {joue.version} (avant 8) : `--artifacts-path` n existe pas, la sortie "
            "de build (`bin`, `obj`) est déposée DANS le projet audité — la lecture seule (G-1) "
            "n est pas garantie sur ce chemin"
        )
    exerces: list[str] = []
    non_exerces: list[str] = []
    detail: list[dict] = []
    motifs_non_joues: list[str] = []
    for fait in joue.cibles:
        relatif = _rel(fait.chemin, cible)
        identifiant = f"dotnet:{relatif}"
        tournes = [e for e in fait.essais if e.verdict != "non_execute"]
        rouges = [e for e in tournes if e.verdict == "non_passant"]
        (exerces if fait.statut == "joue" else non_exerces).append(identifiant)
        detail.append({
            "cible": relatif, "statut": fait.statut, "code": fait.code,
            "tests_executes": len(tournes), "rouges": len(rouges),
            "non_executes": len(fait.essais) - len(tournes), "obstacle": fait.obstacle,
        })
        for essai in rouges[:PLAFOND_ROUGES]:
            identifiant_rouge = f"suite-rouge:{essai.id}"
            findings.append(Finding(
                id=identifiant_rouge,
                classe=classes.SUITE_ROUGE,
                localisation=str(fait.chemin),
                message=(
                    f"[{PAN}] la suite `dotnet test` du projet est ROUGE : test {essai.id} — "
                    f"{essai.pourquoi}. Un test du back .NET échoue ; {len(tournes)} test(s) "
                    f"exécuté(s) sur {relatif}, dont {len(rouges)} rouge(s)"
                ),
                severite="bloquant",
                risque=coter(PAN, identifiant_rouge, str(fait.chemin)),
            ))
        if len(rouges) > PLAFOND_ROUGES:
            notes.append(
                f"dotnet : {len(rouges)} tests rouges sur {relatif}, {PLAFOND_ROUGES} nommés "
                "(plafond) — les autres sont dans la trace de `dotnet test`"
            )
        if fait.statut == "echec_entier":
            identifiant_entier = f"suite-rouge:suite-entiere:{relatif}"
            findings.append(Finding(
                id=identifiant_entier,
                classe=classes.SUITE_ROUGE,
                localisation=str(fait.chemin),
                message=(
                    f"[{PAN}] `dotnet test {relatif}` s est terminé en échec (code {fait.code}) "
                    "sans qu aucun test n ait tourné et sans obstacle d environnement lisible : "
                    "le projet ne se construit pas ou la suite ne démarre pas. Fin de trace : "
                    f"{fait.queue}"
                ),
                severite="bloquant",
                risque=coter(PAN, identifiant_entier, str(fait.chemin)),
            ))
        elif fait.statut == "obstacle":
            motifs_non_joues.append(f"{relatif} : {fait.obstacle}")
        elif fait.statut == "aucun_test":
            motifs_non_joues.append(
                f"{relatif} : `dotnet test` a rendu le code {fait.code} sans exécuter AUCUN test "
                "(aucun test découvert, ou tous ignorés) — jamais un succès. Fin de trace : "
                f"{fait.queue}"
            )
    total = len(joue.cibles)
    surface = {
        "inventorie": total, "exerce": len(exerces),
        "ratio": round(len(exerces) / total, 4) if total else 1.0, "seuil": SEUIL,
        "elements_exerces": sorted(exerces), "elements_non_exerces": sorted(non_exerces),
        "entrants_hors_ratio": [], "cibles": detail, "sdk": joue.version,
    }
    if findings:
        non_juge = [*NON_JUGE, *notes, *(f"dotnet : non jouée — {m}" for m in motifs_non_joues)]
        return SortieAdaptateur(
            NOM, PAN, str(cible), "FAIL", findings=findings, non_juge=non_juge, surface=surface
        )
    if motifs_non_joues:
        # Au moins une cible n a exécuté aucun test, et aucune n est rouge : ni PASS (une cible
        # n est pas mesurée) ni FAIL (rien ne l accuse). Le motif est la dernière ligne.
        return SortieAdaptateur(
            NOM, PAN, str(cible), "SKIP",
            non_juge=[*NON_JUGE, *notes, "dotnet : " + " ; ".join(motifs_non_joues)],
        )
    return SortieAdaptateur(
        NOM, PAN, str(cible), "PASS", non_juge=[*NON_JUGE, *notes], surface=surface
    )

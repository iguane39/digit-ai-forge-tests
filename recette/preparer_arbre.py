"""TF-2467 — préparer un arbre de travail NEUF de forge-tests, hors ligne, en une commande.

Un `git worktree add` ou un clone neuf ne porte que les fichiers suivis. Or la recette mesure les
deux bancs d'essai (`fixtures/banc-rouge`, `fixtures/banc-vert`) avec des préalables que git ne
livre pas : l'environnement Python des essais du back (`backend/.venv`), les dépendances du front
(`frontend/node_modules`) et son build (`frontend/dist`). Sans eux, 12 pans sur 21 sont NON
MESURABLES et la section `dashboard` échouait à `check_html` sur le texte des préalables absents :
un faux rouge, mesuré le 12/11/2026 par l'agent du lot ft puis le 13/11/2026 sur un arbre neuf.

La commande, jouée depuis la racine du dépôt, est la seule à connaître (`COMMANDE`) :

    uv run --frozen --offline python recette/preparer_arbre.py

`uv run --frozen --offline` crée l'environnement du dépôt lui-même (`.venv` racine) depuis le
verrou et le cache de `uv`, sans réseau ; le script prépare ensuite les deux bancs. Il ne refait
que ce qui manque ou ce qui est périmé (relancé sur un arbre prêt, il ne joue rien), n'utilise que
la bibliothèque standard et ne parle à aucun serveur : `uv sync --frozen --offline` et
`npm ci --offline` lisent le cache du poste. Un cache incomplet est un échec DIT (code 1, sortie de
l'outil à l'appui), pas un contournement par le réseau.

Codes de sortie : 0 arbre prêt · 1 une étape a échoué · 3 un outil (`uv`, `npm`) est introuvable
ou, avec `--verifier`, des préalables manquent. `--verifier` ne modifie rien.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
BANCS = ("banc-rouge", "banc-vert")

#: La commande unique que le contrat d'agent de campagne nomme pour tout arbre de forge-tests.
COMMANDE = "uv run --frozen --offline python recette/preparer_arbre.py"

#: Délai d'une étape (secondes). Le build d'un front a pris 68 s à froid sur ce poste.
DELAI_ETAPE_S = 600


@dataclass(frozen=True)
class Etape:
    """Une étape de préparation : ce qu'elle lance, où, et ce qu'elle doit laisser sur le disque."""

    libelle: str
    dossier: Path
    argv: tuple[str, ...]
    produit: Path
    #: Ce dont le produit dérive, pour juger qu'il est PÉRIMÉ : `SOURCES` (fichiers suivis
    #: par git sous `frontend/`), `VERROU` (`package-lock.json`), `VERROU_UV` (`uv.lock`, que
    #: `uv sync --frozen` lit), ou vide (jamais périmé).
    depend_de: str = ""


#: Valeurs de `Etape.depend_de`.
SOURCES = "sources"
VERROU = "verrou"
VERROU_UV = "verrou-uv"

#: Dossiers que `npm` écrit lui-même : jamais une source d'un build.
_PRODUITS_DU_FRONT = ("dist", "node_modules")


def etapes(racine: Path = RACINE) -> list[Etape]:
    """Les étapes dans l'ordre : le build d'un front suit l'installation de ses dépendances."""
    sortie: list[Etape] = []
    for banc in BANCS:
        dossier = racine / "fixtures" / banc
        back, front = dossier / "backend", dossier / "frontend"
        sortie += [
            Etape(f"{banc} : environnement Python des essais", back,
                  ("uv", "sync", "--frozen", "--offline"), back / ".venv", VERROU_UV),
            Etape(f"{banc} : dépendances du front", front,
                  ("npm", "ci", "--offline"), front / "node_modules", VERROU),
            Etape(f"{banc} : build du front", front, ("npm", "run", "build"), front / "dist",
                  SOURCES),
        ]
    return sortie


def prerequis_absents(racine: Path = RACINE) -> list[Etape]:
    """Les étapes dont le produit manque sur le disque (liste vide : l'arbre est prêt)."""
    return [etape for etape in etapes(racine) if not etape.produit.is_dir()]


# --- Build périmé (06/12/2026) : un produit plus ancien que ce dont il dérive est périmé ---
# Choix de l'empreinte : la DATE DE MODIFICATION (mtime) des fichiers sur le disque, et non la date
# du dernier commit. L'horodatage disque voit ce que le build a RÉELLEMENT lu : une source éditée
# non commitée, un changement de branche, un `git pull`, un `stash pop` réécrivent le fichier donc
# avancent son mtime ; la date de commit les rate tous (elle ne bouge pas à un changement de
# branche vers un commit plus ancien, ni à une édition non commitée), et elle dépend de l'horloge
# de l'auteur plutôt que de celle de ce poste. Le coût de l'autre sens est une reconstruction
# INUTILE (un mtime avancé sans changement de contenu, ex. un `git checkout` qui réécrit le
# fichier), qui coûte une minute et ne fausse aucun verdict ; une date de commit qui rate une
# source périmée sert un build vieux à toute la recette (3 refus V30 faux, 06/12/2026) : l'erreur
# sûre est la première.
# NTFS horodate à 100 ns : la comparaison stricte (source plus récente que le produit) tient.
def _horodatage(chemin: Path) -> float | None:
    try:
        return chemin.stat().st_mtime
    except OSError:
        return None


def _jour(horodatage: float) -> str:
    return datetime.fromtimestamp(horodatage).strftime("%d/%m/%Y %H:%M:%S")


def _sources_du_front(front: Path) -> list[Path]:
    """Fichiers suivis par git sous `front`, hors `dist` et `node_modules`.

    Hors dépôt git (archive, copie), `git ls-files` échoue : repli sur tous les fichiers du
    dossier, un SUR-ensemble des suivis, donc au pire une reconstruction de trop.
    """
    environnement = {cle: val for cle, val in os.environ.items()
                     if cle not in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE")}
    try:
        issue = subprocess.run(
            ["git", "-C", str(front), "ls-files", "-z", "--", "."],
            capture_output=True, timeout=60, env=environnement,
        )
        suivis = (issue.stdout.decode("utf-8", errors="replace").split("\0")
                  if issue.returncode == 0 else None)
    except (OSError, subprocess.SubprocessError):
        suivis = None
    if suivis is None:
        suivis = [p.relative_to(front).as_posix() for p in front.rglob("*") if p.is_file()]
    return [front / nom for nom in suivis
            if nom and nom.split("/", 1)[0] not in _PRODUITS_DU_FRONT]


def _plus_recent(chemins: Sequence[Path]) -> tuple[Path, float] | None:
    """Le chemin de la modification la plus récente parmi `chemins`, avec son horodatage."""
    datees = [(chemin, h) for chemin in chemins if (h := _horodatage(chemin)) is not None]
    return max(datees, key=lambda paire: paire[1]) if datees else None


def _date_du_build(dist: Path) -> float | None:
    """La date du dernier build : la modification la plus récente dans `dist`.

    Pas la date du seul dossier (elle ne bouge que si une entrée directe change) ni la plus
    ancienne (Windows conserve la date d'origine des fichiers de `public/` copiés dans `dist`).
    """
    contenu = _plus_recent([dist, *dist.rglob("*")])
    return contenu[1] if contenu else None


def _date_des_dependances(node_modules: Path) -> float | None:
    """La date de la dernière installation : `node_modules` ou son verrou caché, le plus récent."""
    contenu = _plus_recent([node_modules, node_modules / ".package-lock.json"])
    return contenu[1] if contenu else None


def _date_de_l_environnement(venv: Path) -> float | None:
    """La date de la dernière synchronisation de `.venv` : le plus récent de `.venv`, de son
    `pyvenv.cfg` (écrit à la création) et de ses `site-packages` (écrits à chaque installation).

    `uv sync` sur un environnement déjà conforme n'écrit RIEN (mesuré le 06/12/2026 : « Checked 34
    packages », aucune date ne bouge) : `preparer` pose donc la date de `.venv` après chaque
    synchronisation réussie, voir `_marquer_synchronise`.
    """
    contenu = _plus_recent([venv, venv / "pyvenv.cfg", venv / "Lib" / "site-packages",
                            *venv.glob("lib/python*/site-packages")])
    return contenu[1] if contenu else None


def _marquer_synchronise(etape: Etape) -> None:
    """Date `.venv` de maintenant après un `uv sync` réussi : il est conforme au verrou.

    Sans cela, un verrou ré-écrit à l'identique (un `git checkout`) rendrait `.venv` périmé pour
    toujours : `uv sync` ne touche rien et la préparation échouerait à chaque appel.
    """
    if etape.depend_de == VERROU_UV:
        os.utime(etape.produit)


def perime(etape: Etape) -> str | None:
    """La raison pour laquelle le produit de `etape`, présent, est plus ancien que ses sources.

    None : produit absent (c'est `prerequis_absents`), sans dépendance déclarée, ou à jour. La
    raison porte les deux dates, celle du produit et celle de la source la plus récente.
    """
    if not etape.produit.is_dir() or not etape.depend_de:
        return None
    if etape.depend_de == SOURCES:
        source = _plus_recent(_sources_du_front(etape.dossier))
        date_produit = _date_du_build(etape.produit)
    elif etape.depend_de == VERROU_UV:
        source = _plus_recent([etape.dossier / "uv.lock"])
        date_produit = _date_de_l_environnement(etape.produit)
    else:
        source = _plus_recent([etape.dossier / "package-lock.json"])
        date_produit = _date_des_dependances(etape.produit)
    if source is None or date_produit is None or source[1] <= date_produit:
        return None
    return (f"périmé : {etape.produit.name} du {_jour(date_produit)} est plus ancien que "
            f"{source[0].name} du {_jour(source[1])}")


def a_preparer(racine: Path = RACINE) -> list[tuple[Etape, str]]:
    """Les étapes à jouer, avec leur raison : produit « absent », ou « périmé : … » (deux dates)."""
    sortie: list[tuple[Etape, str]] = []
    for etape in etapes(racine):
        if not etape.produit.is_dir():
            sortie.append((etape, "absent"))
        elif (raison := perime(etape)) is not None:
            sortie.append((etape, raison))
    return sortie


def prerequis_perimes(racine: Path = RACINE) -> list[tuple[Etape, str]]:
    """Les étapes dont le produit, présent, est plus ancien que ses sources, avec leur raison.

    Le jugement de `a_preparer`, sans les produits absents : la recette (`verifier_corpus.py`) et
    `--verifier` lisent ainsi la même péremption que la préparation, sans la recalculer.
    """
    return [(etape, raison) for etape, raison in a_preparer(racine) if raison != "absent"]


def lignes_prerequis_perimes(perimes: Sequence[tuple[Etape, str]]) -> list[str]:
    """Les lignes que la recette et `--verifier` impriment : produit, deux dates, LA commande."""
    lignes = [f"  PRÉREQUIS PÉRIMÉ — {len(perimes)} élément(s) plus anciens que leurs sources :"]
    for etape, raison in perimes:
        lignes.append(f"             -> {etape.libelle} : {raison}")
    lignes.append(f"  Les refaire, hors ligne, depuis la racine du dépôt : {COMMANDE}")
    return lignes


def lignes_prerequis_absents(absents: Sequence[Etape], racine: Path = RACINE) -> list[str]:
    """Les lignes que la recette et `--verifier` impriment : quoi manque, et LA commande."""
    lignes = [f"  PRÉREQUIS ABSENT — arbre de travail neuf : {len(absents)} élément(s) manquent :"]
    for etape in absents:
        try:
            chemin = etape.produit.relative_to(racine).as_posix()
        except ValueError:
            chemin = str(etape.produit)
        lignes.append(f"             -> {chemin}")
    lignes.append(f"  Les préparer, hors ligne, depuis la racine du dépôt : {COMMANDE}")
    return lignes


#: Les deux formes RÉELLES du message d'un paquet absent du cache quand l'étape tourne hors ligne,
#: relevées le 14/11/2026 en jouant chaque étape sur un cache vide (TF-2524) :
#:   npm : « request to https://registry.npmjs.org/yallist/-/yallist-3.1.1.tgz failed: cache mode
#:         is 'only-if-cached' but no cached response is available » (code ENOTCACHED) ;
#:   uv  : « Network connectivity is disabled, but the requested data wasn't found in the cache
#:         for: `https://files.pythonhosted.org/…/pywin32-312-cp313-cp313-win_amd64.whl` ».
#: Motifs SPÉCIFIQUES : un échec d'une autre nature (build, version, droits) ne se dit pas « réseau
#: requis » — le symétrique du défaut ferait chercher le réseau là où il n'est pas la cause.
_PAQUET_ABSENT_DU_CACHE = (
    re.compile(r"request to (\S+) failed: cache mode is 'only-if-cached'"),
    re.compile(r"requested data wasn't found in the cache for:\s*`([^`]+)`"),
)


def paquet_absent_du_cache(sortie: str) -> str | None:
    """Le fichier du paquet que le cache du poste n'a pas, lu dans la sortie de l'outil, ou None."""
    for motif in _PAQUET_ABSENT_DU_CACHE:
        trouve = motif.search(re.sub(r"\s+", " ", sortie or ""))
        if trouve:
            return trouve.group(1).rstrip("/").rsplit("/", 1)[-1]
    return None


def commande_en_ligne(etape: Etape) -> str:
    """La commande de l'étape SANS `--offline` : celle qui remplit le cache, depuis son dossier."""
    return " ".join(arg for arg in etape.argv if arg != "--offline")


def preparer(
    racine: Path = RACINE,
    executer: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    chercher: Callable[[str], str | None] = shutil.which,
) -> int:
    """Joue les étapes manquantes, une à une. 0 prêt · 1 étape en échec · 3 outil introuvable."""
    a_faire = a_preparer(racine)
    if not a_faire:
        print("arbre déjà prêt : rien à préparer")
        return 0
    for rang, (etape, raison) in enumerate(a_faire, start=1):
        exe = chercher(etape.argv[0])
        if exe is None:
            print(f"PRÉREQUIS ABSENT — outil « {etape.argv[0]} » introuvable dans le PATH : "
                  f"« {etape.libelle} » ne peut pas être préparé")
            return 3
        print(f"[{rang}/{len(a_faire)}] {etape.libelle} : {' '.join(etape.argv)}", flush=True)
        if raison != "absent":
            print(f"      {raison} : l'étape est rejouée", flush=True)
        debut = time.monotonic()
        try:
            issue = executer(
                [exe, *etape.argv[1:]], cwd=etape.dossier, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=DELAI_ETAPE_S,
            )
        except subprocess.TimeoutExpired:
            print(f"ÉCHEC — « {etape.libelle} » dépasse {DELAI_ETAPE_S} s")
            return 1
        duree = time.monotonic() - debut
        if issue.returncode != 0:
            sortie = (issue.stdout or "") + (issue.stderr or "")
            print(f"ÉCHEC — « {etape.libelle} » : code {issue.returncode} après {duree:.0f} s")
            print(sortie.strip()[-1200:])
            absent = paquet_absent_du_cache(sortie)
            if absent is not None:
                # TF-2524 : la cause est lue, pas supposée — et dite en clair, avec le geste.
                try:
                    dossier = etape.dossier.relative_to(racine).as_posix()
                except ValueError:
                    dossier = str(etape.dossier)
                print(f"  RÉSEAU REQUIS — le paquet « {absent} » manque au cache du poste, et "
                      f"cette étape tourne HORS LIGNE : elle ne peut pas le télécharger. Remplir "
                      f"le cache en ligne, depuis {dossier} : `{commande_en_ligne(etape)}`, "
                      f"puis rejouer : {COMMANDE}")
            else:
                print("  Hors ligne, l'étape lit le cache du poste : s'il est incomplet, le "
                      "remplir en ligne (uv sync, npm ci sans --offline), puis rejouer la "
                      "commande.")
            return 1
        if not etape.produit.is_dir():
            print(f"ÉCHEC — « {etape.libelle} » : code 0 mais {etape.produit} reste absent")
            return 1
        _marquer_synchronise(etape)
        if (encore := perime(etape)) is not None:
            # Un build « réussi » qui laisse le produit périmé rejouerait à chaque appel : se dit.
            print(f"ÉCHEC — « {etape.libelle} » : code 0 mais {encore}")
            return 1
        print(f"      fait en {duree:.0f} s -> {etape.produit}", flush=True)
    print(f"arbre prêt : {len(a_faire)} étape(s) jouée(s)")
    return 0


def main(argv: Sequence[str] | None = None, racine: Path = RACINE) -> int:
    parser = argparse.ArgumentParser(
        prog="preparer_arbre",
        description="Prépare, hors ligne, les bancs d'un arbre de travail neuf de forge-tests.",
    )
    parser.add_argument(
        "--verifier", action="store_true",
        help="ne modifie rien : liste les préalables absents (code 3), sinon rend 0",
    )
    args = parser.parse_args(argv)
    if args.verifier:
        absents = prerequis_absents(racine)
        perimes = prerequis_perimes(racine)
        if not absents and not perimes:
            print("arbre prêt : aucun préalable absent ni périmé")
            return 0
        if absents:
            for ligne in lignes_prerequis_absents(absents, racine):
                print(ligne)
        if perimes:
            for ligne in lignes_prerequis_perimes(perimes):
                print(ligne)
        return 3
    return preparer(racine)


if __name__ == "__main__":
    sys.exit(main())

"""Livrables d audit — cahiers dérivés, jeux de données synthétiques, dashboard autonome.

Un audit produisait jusqu ici un rapport : une liste de constats, lisible par qui connaît le
framework. Ce paquet en tire les trois documents qu une équipe utilise réellement — deux
cahiers de tests et un tableau de bord — sans qu aucun ne soit écrit à la main.

Garde-fou G-1, appliqué ici comme au générateur de cas : **les cahiers et le jeu de données
ne sont jamais écrits dans le projet audité.** Leur dossier de dépôt est EXTÉRIEUR au projet et
désigné par l opérateur, et la vérification n est pas une convention de nommage : le chemin est
résolu, et s il tombe sous la racine auditée, la production est refusée avant d écrire quoi que
ce soit.

Le dashboard fait exception, et la seule (TF-2926, consigne du porteur du 30/11/2026 : « il
devrait être dans le dossier de chaque projet, pas dans le dossier de la forge ») : il s écrit
dans `<projet>/output/`, que l audit exclut de son périmètre (`exclusions.HORS_PRODUIT`). La
forge ne s y audite donc jamais elle-même, et le produit garde le rapport de ses tests chez lui.

R-40 (17/08, TF-0349) : ce dépôt hors projet ne fait pas de ces cahiers des propositions
terminales. Les cas qu ils portent naissent « à adopter et exécuter » et doivent être SOLDÉS
par le projet (adoptés, `non_testable` motivés, ou écartés par décision humaine nommée) —
le cahier publie ce solde en tête.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import sys
from pathlib import Path

from forge_tests import adoption as _adoption
from forge_tests import declarations as _declarations
from forge_tests.adaptateurs import REGISTRE
from forge_tests.livrables import cahiers as _cahiers
from forge_tests.livrables import dashboard as _dashboard
from forge_tests.livrables import exigences as _exigences
from forge_tests.livrables import jeux as _jeux
from forge_tests.livrables import surface as _surface
from forge_tests.livrables.nommage import (
    empreinte,
    empreinte_fichier,
    nommer,
    serialiser_rapport,
)

VARIABLE_PRODUIT = "FORGE_TESTS_PRODUIT"


class DepotInterdit(RuntimeError):
    """G-1 — le dossier de livrables tombe dans le projet audité. Rien n est écrit."""


def _verifier_hors_projet(dossier: Path, cible: Path) -> None:
    racine, depot = Path(cible).resolve(), Path(dossier).resolve()
    if depot == racine or racine in depot.parents:
        raise DepotInterdit(
            f"G-1 : « {depot} » est dans le projet audité (« {racine} »). Les livrables sont "
            "DÉRIVÉS et déposés hors du projet : les y déposer reviendrait à ce que la forge "
            "écrive chez l audité, puis s auditise elle-même au run suivant. Choisir un dossier "
            "extérieur"
        )


DOSSIER_DASHBOARD = "output"


def dossier_dashboard(cible: Path) -> Path:
    """TF-2926 — le dashboard vit chez le produit, dans `<cible>/output/`.

    C est le seul dossier du projet que la forge écrit : l audit l exclut de son périmètre, si
    bien que le dashboard d un run n est jamais audité par le run suivant.
    """
    return Path(cible).resolve() / DOSSIER_DASHBOARD


def copier_en_output(dashboard: Path, cible: Path) -> Path:
    """TF-1808 — copie le dashboard DATÉ dans `<cible>/output/`, sous son nom daté.

    Depuis TF-2926, `produire` écrit le dashboard directement dans `<cible>/output/` : cette
    copie ne sert plus qu à rapatrier un dashboard produit ailleurs par une version antérieure.

    ETAPE-MEP § 4 du pilot exige « le dashboard de tests (copie datée dans `output\\`) ». Seul
    ce fichier entre dans le projet, et seulement sous `output/` : l audit exclut ce dossier de
    son périmètre (`exclusions.HORS_PRODUIT`), la forge ne s y audite donc jamais elle-même.
    Une copie de même nom et de même contenu n est pas réécrite ; un contenu différent sous le
    même nom est refusé, jamais écrasé.
    """
    import shutil

    dashboard, cible = Path(dashboard).resolve(), Path(cible).resolve()
    destination = cible / "output" / dashboard.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if destination.read_bytes() == dashboard.read_bytes():
            return destination
        raise FileExistsError(
            f"{destination} existe avec un autre contenu : une copie datée ne s écrase pas"
        )
    shutil.copyfile(dashboard, destination)
    return destination


def nom_du_produit(cible: Path, referentiel: dict | None) -> str:
    """Nom du produit — déclaré, sinon lu au référentiel, sinon le dossier. Jamais inventé."""
    from forge_tests.authentification import charger_env

    charger_env(cible)
    declare = (os.environ.get(VARIABLE_PRODUIT) or "").strip()
    if declare:
        return declare
    if referentiel and referentiel.get("projet"):
        return str(referentiel["projet"])
    return Path(cible).resolve().name


def produire(
    rapport: dict,
    cible: Path,
    dossier: Path | None,
    precedent: dict | None = None,
    jour: _dt.date | None = None,
    rapport_nom: str | None = None,
    avec_dashboard: bool = True,
) -> dict[str, Path]:
    """Écrit les livrables et renvoie leurs chemins, par nature.

    `dossier` reçoit les cahiers et le jeu de données, HORS du projet (G-1). Le dashboard
    s écrit dans `<cible>/output/` (TF-2926). Avec `dossier` à None, seul le dashboard est
    écrit ; le jeu et les cas des cahiers sont calculés en mémoire, parce que le dashboard
    les montre.

    L ordre n est pas arbitraire : le jeu de données est écrit AVANT les cahiers, parce que
    ceux-ci scellent son empreinte. Un cahier qui citerait un jeu non encore produit
    scellerait une promesse au lieu d un fait.
    """
    cible = Path(cible).resolve()
    if dossier is not None:
        dossier = Path(dossier).resolve()
        _verifier_hors_projet(dossier, cible)
        dossier.mkdir(parents=True, exist_ok=True)

    # RT-18 : les déclarations du projet s appliquent AUSSI quand on passe par `produire()`
    # sans le CLI — sinon deux chemins d appel donneraient deux rapports. Appliquées ICI, AVANT
    # le sceau : placées plus bas, elles mutaient le rapport APRÈS son empreinte, et deux runs
    # du même audit ne scellaient plus le même document — le déterminisme des cahiers, vérifié
    # en recette, tombait. `appliquer` est idempotent : l appeler après le CLI ne double rien.
    _declarations.appliquer(rapport, cible)

    referentiel = _exigences.charger(_exigences.chemin_declare(cible))
    produit = nom_du_produit(cible, referentiel)
    date = (jour or _dt.date.today()).strftime("%Y-%m-%d")
    canonique = serialiser_rapport(rapport)

    chapitres_bruts = _surface.repartir(rapport, REGISTRE)

    # 1. Jeu de données — vérifié synthétique AVANT écriture, jamais après.
    jeu = _jeux.construire(chapitres_bruts, produit)
    if dossier is not None:
        # Le contrôle garde l ÉCRITURE du jeu. Sans --livrables le jeu n est pas écrit : le
        # dashboard n en montre que les identifiants, et il passe son propre garde-fou des
        # secrets avant d être écrit (TF-2926 : 4 produits sur 20 restaient sans dashboard).
        _jeux.verifier(jeu, cible)
    texte_jeu = json.dumps(jeu, ensure_ascii=False, indent=2) + "\n"
    chemin_jeu = None
    if dossier is not None:
        chemin_jeu = nommer(produit, "Jeu de donnees de tests", ".json", dossier, jour)
        chemin_jeu.write_text(texte_jeu, encoding="utf-8", newline="\n")

    contexte = {
        "produit": produit,
        "date": date,
        "verdict": rapport.get("verdict"),
        "rapport_nom": rapport_nom or "(rapport produit par ce run)",
        "rapport_sha": empreinte(canonique),
        "exigences_chemin": referentiel["chemin"] if referentiel else "",
        "exigences_sha": empreinte_fichier(Path(referentiel["chemin"])) if referentiel else "",
        "exigences_nombre": len(referentiel["exigences"]) if referentiel else 0,
        "jeu_nom": chemin_jeu.name if chemin_jeu else "(non écrit : audit sans --livrables)",
        "jeu_sha": empreinte(texte_jeu),
    }

    # 2. Cahiers — un chapitre par déclaration d adaptateur, un cas ou un « non couvert » par
    #    élément. L exhaustivité est une propriété vérifiable, pas une intention.
    # RT-13 puis R-40 : les déclarations du PROJET (lecture seule, G-1) — un cas soldé (adopté,
    # non testable motivé, écarté nommé) sort du reste-à-faire, et le solde du cahier descend
    # au lieu de rester figé.
    adoptions = _adoption.charger(cible)
    chapitres = [_cahiers.cas_du_chapitre(c, referentiel, adoptions) for c in chapitres_bruts]
    chemins: dict[str, Path] = {}
    if dossier is not None:
        chemins["jeu"] = chemin_jeu
        for famille, nature in (
            ("fonctionnel", "Cahier de tests fonctionnels"),
            ("technique", "Cahier de tests techniques"),
        ):
            corps = _cahiers.construire(
                famille, f"{produit} — {nature.lower()}", chapitres, contexte, referentiel
            )
            chemin = nommer(produit, nature, ".md", dossier, jour)
            chemins[famille] = _cahiers.ecrire(chemin, corps, contexte)

    if not avec_dashboard:
        return chemins

    # 3. Dashboard — dérivé du SEUL rapport, contrôlé sur ses propres totaux avant d être rendu.
    #    Les chapitres ENRICHIS (cas des cahiers) lui sont passés : le détail dépliable de la
    #    page porte les mêmes références stables que les cahiers (TF-0153, barre B1).
    page = _dashboard.construire(
        rapport, contexte, chapitres_bruts, precedent, chapitres_cas=chapitres
    )
    ecarts = _dashboard.controler(page, rapport)
    if ecarts:
        raise RuntimeError(
            "dashboard : les totaux affichés divergent du rapport — " + " · ".join(ecarts)
        )
    # Contrôle pré-génération (contrat pilot §2 bis) : la forge vérifie son gabarit contre les
    # règles courantes AVANT de livrer. Une dérive ne bloque pas (le run reste borné) : elle
    # s imprime pour le ledger et remonte au pilot en candidature TODO — le sidecar est déposé
    # à côté des livrables, donc HORS du projet audité, et se remet à `<pilot>\input\`.
    derives = _dashboard.controle_pregeneration(page)
    if derives and dossier is None:
        # Sans dossier hors projet, la candidature ne s écrit nulle part : jamais chez le
        # produit, où elle n a rien à faire. Elle se DIT, pour le ledger du run.
        print(
            "[pré-génération §2 bis] DERIVE — "
            + " ; ".join(derives)
            + " · candidature TODO non écrite (audit sans --livrables) : à remonter au pilot",
            file=sys.stderr,
        )
    elif derives:
        sidecar = dossier / "candidature-gabarit-dashboard.tf.jsonl"
        contenu = (
            "Contrôle pré-génération (§2 bis) du gabarit dashboard de forge-tests : "
            + " ; ".join(derives)
            + ". Remettre ce gabarit à niveau dans la forge (campagne mandatée)."
        )
        ligne = {
            "schema": 1,
            "titre": "Gabarit dashboard forge-tests : dérive détectée par le contrôle "
            "pré-génération (§2 bis)",
            "contenu": contenu,
            "demandeur": f"contrôle pré-génération forge-tests (produit {produit})",
            "source": "forge_tests.livrables.dashboard.controle_pregeneration — exécuté à la "
            "génération des livrables",
            "date_demande": date,
            "forges_cibles_initiales": ["forge-tests"],
            "score": {"gain": 2, "preuve": 3, "effort": 2},
            "preuve_du_cout": "chaque run de tests livre un dashboard en écart avec les règles "
            "du socle tant que le gabarit n est pas remis à niveau",
        }
        sidecar.write_text(
            json.dumps(ligne, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
        print(
            "[pré-génération §2 bis] DERIVE — "
            + " ; ".join(derives)
            + f" · candidature TODO écrite : {sidecar}",
            file=sys.stderr,
        )
    else:
        # Sur stderr (TF-2926) : le dashboard s écrit désormais à chaque audit, et `--json` doit
        # laisser un stdout JSON PUR.
        print(
            "[pré-génération §2 bis] PASS — gabarit dashboard conforme aux règles courantes",
            file=sys.stderr,
        )
    # TF-2926 — le dashboard s écrit CHEZ LE PRODUIT, sous `output/`, jamais dans le dossier de
    # la forge. L indice se calcule dans ce dossier : c est là que vivent les versions du jour.
    chemin_html = nommer(produit, "Dashboard tests", ".html", dossier_dashboard(cible), jour)
    chemins["dashboard"] = _dashboard.ecrire(chemin_html, page, cible)
    return chemins


def resume(chemins: dict[str, Path]) -> str:
    ordre = ("fonctionnel", "technique", "jeu", "dashboard")
    etiquettes = {
        "fonctionnel": "cahier fonctionnel",
        "technique": "cahier technique",
        "jeu": "jeu de donnees",
        "dashboard": "dashboard",
    }
    return "\n".join(
        f"livrable {etiquettes[cle]:<20} -> {chemins[cle]}" for cle in ordre if cle in chemins
    )

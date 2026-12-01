"""TF-2967 — le motif d'un pan NON MESURÉ s'écrit en liste, et `check_html` complet le juge.

Le fait (dashboards produit du 30/11/2026) : `check_html.py` rendait FAIL sur deux dashboards, avec
deux L12 « énumération de données en prose » (« 3 segments clé — valeur enchaînés par des
points-virgules ») sur les cellules des pans non mesurés. Le contrôle pré-génération (§2 bis) disait
PASS : il ne regarde que la PRÉSENCE des marqueurs du gabarit, et la page de la recette n'avait
aucun pan non mesuré dont le motif porte des points-virgules.

La décision du 01/12/2026 : le motif d'un pan non mesuré s'écrit en LISTE dans sa cellule (« une
liste à puces par fait », E-11), et la pré-génération joue `check_html` COMPLET sur une page qui
porte un pan non mesuré. Trois sens tenus ici :
  - ROUGE  — sans liste, `check_html` rend FAIL (L12) et la pré-génération se tait ;
  - VERT   — avec la liste, `check_html` PASS, la pré-génération PASS, et le motif est intégral ;
  - SENS   — un motif d'un seul fait garde son rendu en ligne (rien ne change pour lui).
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from forge_tests.livrables import dashboard as dash

#: Un motif réel de pan non mesuré : quatre faits « clé — valeur » enchaînés par des
#: points-virgules, la forme que prennent les motifs de délai dépassé et de préalable absent.
MOTIF = (
    "suite interrompue — la suite a depasse le delai ; delai — 900 s atteint avant la fin ; "
    "reglage — FORGE_TESTS_DELAI_BACKEND_S a relever ; rejeu — `--reprendre` apres le reglage"
)
MOTIF_SIMPLE = "aucun environnement Python dans le projet analysé"

CONTEXTE = {
    "produit": "Preuve TF-2967", "date": "2026-12-01", "rapport_nom": "r.json",
    "rapport_sha": "0" * 64,
}
ORACLE = Path.home() / ".claude" / "skills" / "digit-ai-page-html" / "scripts" / "check_html.py"


def _pans_non_couverts(motif: str) -> list[dict]:
    return [
        {"pan": "api", "motif": motif, "pour_couvrir": "relever le delai"},
        {"pan": "data", "motif": motif, "pour_couvrir": "relever le delai"},
    ]


def _page(motif: str = MOTIF) -> str:
    """Un chapitre MESURÉ (comme tout vrai dashboard) et deux chapitres de pans non mesurés."""
    non_couverts = _pans_non_couverts(motif)
    rapport = {
        "verdict": "PARTIEL", "seuils": {}, "non_testables": [],
        "pans_non_couverts": non_couverts,
        "findings": [
            {
                "id": "contrainte:email.unique", "pan": "data", "severite": "signale",
                "classe": "element-non-exerce", "message": "email unique : jamais exerce",
                "localisation": "backend/app/models.py", "risque": 5,
            }
        ],
        "actions": [
            {
                "finding_ref": "pan-non-couvert:api", "categorie": "manuelle_utilisateur",
                "etape_cible": "tests", "attendu": "relever le delai",
            }
        ],
    }
    mesure = {
        "famille": "technique", "code": "T1", "titre": "Contraintes", "pans": ["data"],
        "decoupe": "table", "elements": 1, "rattaches": 1, "grise": False,
        "pans_non_couverts": [],
        "sous_chapitres": [
            {
                "libelle": "table utilisateurs",
                "elements": [
                    {
                        "id": "contrainte:email.unique", "etat": "non_exerce",
                        "classe": "element-non-exerce", "message": "email unique : jamais exerce",
                        "risque": 5,
                    }
                ],
            }
        ],
    }
    non_mesures = [
        {
            "famille": famille, "code": code, "titre": titre, "pans": [pan], "decoupe": "table",
            "elements": 0, "rattaches": 0, "grise": True,
            "pans_non_couverts": [non_couverts[rang]], "sous_chapitres": [],
        }
        for rang, (famille, code, titre, pan) in enumerate(
            [("technique", "T2", "Api", "api"), ("technique", "T3", "Donnees", "data")]
        )
    ]
    return dash.construire(rapport, CONTEXTE, [mesure, *non_mesures])


def _juger(page: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    fichier = tmp_path / "dashboard.html"
    dash.ecrire(fichier, page, None)
    return subprocess.run(
        [sys.executable, str(ORACLE), str(fichier)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )


needs_oracle = pytest.mark.skipif(
    not ORACLE.exists(),
    reason="check_html.py du socle absent : la non-mesure est DECLAREE, jamais contournee",
)


@needs_oracle
def test_check_html_complet_pass_sur_une_page_qui_porte_des_pans_non_mesures(
    tmp_path: Path,
) -> None:
    """ROUGE avant TF-2967 : FAIL, des L12 « énumération de données en prose » sur les cellules des
    pans non mesurés (table des pans, table « pans non couverts », en-tête du chapitre)."""
    resultat = _juger(_page(), tmp_path)

    sortie = (resultat.stdout or "") + (resultat.stderr or "")
    assert "L12 (données)" not in sortie, sortie[:1500]
    assert resultat.returncode == 0, sortie[:1500]


def test_la_pregeneration_et_check_html_s_accordent_sur_un_pan_non_mesure(
    tmp_path: Path,
) -> None:
    """Le défaut du 30/11 était un DÉSACCORD : §2 bis PASS, `check_html` FAIL. Les deux verdicts
    se lisent ici sur la MÊME page ; la pré-génération ne dit rien tant qu'un oracle plus
    large la contredirait."""
    page = _page()
    assert dash.controle_pregeneration(page) == []
    if ORACLE.exists():
        assert _juger(page, tmp_path).returncode == 0


def test_le_motif_d_un_pan_non_mesure_est_une_liste_et_reste_integral() -> None:
    """Chaque fait du motif a SA puce, et rien n'est perdu : la liste n'est pas un résumé."""
    page = _page()
    for fait in (
        "suite interrompue — la suite a depasse le delai",
        "delai — 900 s atteint avant la fin",
        "reglage — FORGE_TESTS_DELAI_BACKEND_S a relever",
        "rejeu — `--reprendre` apres le reglage",
    ):
        assert f"<li>{fait}</li>" in page, f"fait absent de la liste : {fait!r}"
    # Aucune cellule, aucun paragraphe ne porte plus l'énumération en prose, séparée par « ; ».
    assert "le delai ; delai" not in re.sub(r"<[^>]+>", "", page).replace("\n", " ")


def test_les_trois_emplacements_du_motif_portent_la_liste() -> None:
    """Table de synthèse (lecture), en-tête du chapitre, table des pans non couverts."""
    page = _page()
    assert page.count('<ul class="motifs">') >= 5, page.count('<ul class="motifs">')
    # le tableau « pans non couverts » : la cellule du motif est une liste
    table = page[page.index('id="table-pans-non-couverts"'):]
    assert re.search(r'<td[^>]*><ul class="motifs">', table[: table.index("</table>")])


def test_un_motif_d_un_seul_fait_garde_son_rendu_en_ligne() -> None:
    """SENS INVERSE : le correctif ne transforme pas en liste ce qui n'est pas une énumération."""
    page = _page(MOTIF_SIMPLE)
    assert '<ul class="motifs">' not in page
    assert f"non testé — api : {MOTIF_SIMPLE}" in page


@needs_oracle
def test_check_html_complet_pass_avec_un_motif_d_un_seul_fait(tmp_path: Path) -> None:
    assert _juger(_page(MOTIF_SIMPLE), tmp_path).returncode == 0

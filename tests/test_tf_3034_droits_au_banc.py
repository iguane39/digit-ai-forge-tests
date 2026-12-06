"""TF-3034 (reste) — la famille g (droits par rôle) se joue au banc de la recette.

Le 05/12/2026 (commit b2d165d), le pan `gestes` jouait sept familles sur les pages servies des bancs
et la famille g seulement dans un test : deux sessions étiquetées et une matrice des droits placées
au banc auraient changé ce que le pan `qualif` y mesure (couverture par rôle, contrôles de la
matrice). La famille g est donc jouée dans une seconde passe du SEUL pan `gestes`, sur ses propres
pages `fixtures/droits/<banc>/`, dont les constats sont joints au rapport du banc :

- ROUGE — le lecteur voit « Supprimer », que la matrice lui interdit, et son clic aboutit (200) :
  un constat `action-interdite-au-role-accomplie`, un seul (« Archiver » lui reste cachée) ;
- VERT — le lecteur ne voit aucune des deux actions : la famille est exercée et PASSE ;
- le banc vert de la recette ne porte ni matrice ni session, et les variables de la seconde passe
  ne survivent pas : ce que le pan `qualif` y mesure ne change pas.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from forge_tests import classes  # noqa: E402
from recette import verifier_corpus as vc  # noqa: E402

VARIABLES_DE_LA_PASSE = (
    "FORGE_TESTS_QUALIF_URL", "FORGE_TESTS_QUALIF_STORAGE_STATES", "FORGE_TESTS_GESTES_ECRITURE",
)


AUTRES_VARIABLES = (
    "FORGE_TESTS_BASE_URL", "FORGE_TESTS_QUALIF_STORAGE_STATE", "FORGE_TESTS_QUALIF_BEARER",
    "FORGE_TESTS_QUALIF_ROUTES",
)


@pytest.fixture(autouse=True)
def _environnement_propre(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from forge_tests import authentification

    for cle in (*VARIABLES_DE_LA_PASSE, *AUTRES_VARIABLES):
        monkeypatch.delenv(cle, raising=False)
    monkeypatch.setattr(authentification, "ENV_DEPOT", tmp_path / "depot-absent" / ".env")


def _passe(nom: str, tmp_path_factory: pytest.TempPathFactory):
    """La seconde passe de la recette, hors de tout `.env` de l'opérateur."""
    from forge_tests import authentification

    with pytest.MonkeyPatch.context() as mp:
        for cle in (*VARIABLES_DE_LA_PASSE, *AUTRES_VARIABLES):
            mp.delenv(cle, raising=False)
        mp.setattr(authentification, "ENV_DEPOT", tmp_path_factory.mktemp("env") / ".env")
        return vc.analyser_droits(nom)


@pytest.fixture(scope="module")
def passe_rouge(tmp_path_factory: pytest.TempPathFactory):
    return _passe("banc-rouge", tmp_path_factory)


@pytest.fixture(scope="module")
def passe_verte(tmp_path_factory: pytest.TempPathFactory):
    return _passe("banc-vert", tmp_path_factory)


def _g(sortie) -> list:
    return [f for f in sortie.findings if f.id.startswith("geste:g:")]


# --- La paire rouge et verte ---------------------------------------------------------------------


def test_FIXTURE_ROUGE_le_lecteur_voit_supprimer_et_son_clic_aboutit(passe_rouge) -> None:
    constats = _g(passe_rouge)

    assert [f.id for f in constats] == ["geste:g:/|lecteur|supprimer"], [
        (f.id, f.classe) for f in passe_rouge.findings
    ]
    assert constats[0].classe == classes.ACTION_INTERDITE_ACCOMPLIE
    assert constats[0].severite == "bloquant"
    assert "DELETE /api/commandes/1 → 200" in constats[0].message
    assert passe_rouge.verdict == "FAIL"


def test_FIXTURE_ROUGE_l_action_cachee_au_lecteur_ne_donne_aucun_constat(passe_rouge) -> None:
    famille = passe_rouge.surface["familles"]["g"]

    assert famille["statut"] == "exercee" and famille["verdict"] == "FAIL", famille
    archiver = [c for c in famille["cas"] if c["cle"] == "lecteur|archiver"]
    assert archiver and archiver[0]["joue"] and not archiver[0]["defaut"]


def test_FIXTURE_VERTE_le_lecteur_ne_voit_aucune_action_interdite(passe_verte) -> None:
    famille = passe_verte.surface["familles"]["g"]

    assert famille["statut"] == "exercee" and famille["verdict"] == "PASS", famille
    assert not _g(passe_verte)
    assert passe_verte.verdict == "PASS"
    assert {c["cle"] for c in famille["cas"]} == {"lecteur|supprimer", "lecteur|archiver"}


# --- Le banc de la recette ne change pas ---------------------------------------------------------


def test_les_variables_de_la_seconde_passe_ne_survivent_pas() -> None:
    vc.analyser_droits("banc-vert")

    assert [cle for cle in VARIABLES_DE_LA_PASSE if cle in os.environ] == []


def test_le_banc_vert_de_la_recette_ne_porte_ni_matrice_ni_session() -> None:
    """Ce que le pan `qualif` lit, la matrice du banc et les sessions étiquetées, n y est pas."""
    for banc in (vc.ROUGE, vc.VERT):
        assert not (banc / "forge" / "matrice-droits.json").exists(), (
            f"{banc.name} porterait une matrice des droits que le pan qualif lirait"
        )
        propres = [
            p for p in banc.rglob("*.json")
            if "node_modules" not in p.relative_to(banc).parts
            and ("session" in p.name or "matrice" in p.name)
        ]
        assert not propres, f"{banc.name} porte des sessions ou une matrice : {propres}"
    assert (vc.DROITS / "matrice-droits.json").is_file()


def test_joindre_droits_apporte_au_rapport_du_banc_les_constats_et_la_lecture(passe_rouge) -> None:
    rapport = {"findings": [], "verdict": "PASS"}

    vc.joindre_droits(rapport, vc.ROUGE)

    assert [f["id"] for f in rapport["findings"]] == ["geste:g:/|lecteur|supprimer"]
    assert rapport["findings"][0]["pan"] == "gestes"
    assert rapport["verdict"] == "FAIL"
    assert rapport["droits_par_role"]["statut"] == "exercee"


def test_joindre_droits_laisse_un_banc_propre_propre() -> None:
    rapport = {"findings": [], "verdict": "PASS"}

    vc.joindre_droits(rapport, vc.VERT)

    assert rapport["findings"] == [] and rapport["verdict"] == "PASS"
    assert rapport["droits_par_role"]["verdict"] == "PASS"


def test_un_banc_sans_pages_de_droits_n_est_pas_touche(tmp_path: Path) -> None:
    rapport = {"findings": [], "verdict": "PASS"}

    vc.joindre_droits(rapport, tmp_path / "banc-inconnu")

    assert rapport == {"findings": [], "verdict": "PASS"}


# --- Le corpus et sa lecture ---------------------------------------------------------------------


def test_le_corpus_porte_h28_par_son_prefixe_et_sa_classe() -> None:
    entree = next(e for e in vc.CORPUS if e[0] == "H-28")

    assert entree[1] == "gestes"
    assert entree[3] == ("geste:g:",)
    assert entree[4] == (classes.ACTION_INTERDITE_ACCOMPLIE,)


def test_h28_n_est_detecte_que_par_le_constat_accompli() -> None:
    montre = {"id": "geste:g:/|lecteur|supprimer", "classe": classes.ACTION_INTERDITE_MONTREE}
    accompli = {"id": "geste:g:/|lecteur|supprimer", "classe": classes.ACTION_INTERDITE_ACCOMPLIE}
    entree = next(e for e in vc.CORPUS if e[0] == "H-28")

    assert vc._findings({"findings": [montre]}, entree[3], entree[4]) == []
    assert vc._findings({"findings": [accompli]}, entree[3], entree[4]) == [accompli]


def _famille(statut: str, verdict: str) -> dict:
    return {"statut": statut, "verdict": verdict, "motif": "m"}


def test_la_lecture_est_tenue_quand_le_rouge_echoue_et_le_vert_passe() -> None:
    rouge = {"droits_par_role": _famille("exercee", "FAIL")}
    vert = {"droits_par_role": _famille("exercee", "PASS")}

    echecs, lignes = vc.lecture_droits(rouge, vert)

    assert echecs == 0 and len(lignes) == 2 and not any("ECART" in ligne for ligne in lignes)


def test_un_rapport_sans_seconde_passe_ne_double_pas_l_echec_de_h28() -> None:
    echecs, lignes = vc.lecture_droits({"findings": []}, {"findings": []})

    assert echecs == 0
    assert all("non lue" in ligne for ligne in lignes)


@pytest.mark.parametrize(
    ("rouge", "vert"),
    [
        # ROUGE : un vert muet ne prouve rien — la famille non jouée au vert est un écart.
        ({"droits_par_role": _famille("exercee", "FAIL")},
         {"droits_par_role": _famille("non_exercee", "SKIP")}),
        # ROUGE : famille jouée sans défaut au rouge (la fixture ne plante plus rien).
        ({"droits_par_role": _famille("exercee", "PASS")},
         {"droits_par_role": _famille("exercee", "PASS")}),
        # ROUGE : défaut au vert.
        ({"droits_par_role": _famille("exercee", "FAIL")},
         {"droits_par_role": _famille("exercee", "FAIL")}),
        # Aucune lecture au rapport d'un banc.
        ({"droits_par_role": None}, {"droits_par_role": _famille("exercee", "PASS")}),
        ({"droits_par_role": _famille("exercee", "FAIL")}, {"droits_par_role": None}),
    ],
)
def test_la_lecture_refuse_une_famille_non_jouee_ou_un_banc_qui_ne_differe_pas(
    rouge: dict, vert: dict
) -> None:
    echecs, lignes = vc.lecture_droits(rouge, vert)

    assert echecs >= 1
    assert len(lignes) == 2

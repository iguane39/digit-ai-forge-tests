"""TF-3023 — la règle d'affichage conjoint se juge au lancement, pas après la campagne.

Le 01/12/2026, `forge_tests --pans back` avec `FORGE_TESTS_MUTATION=1` a tourné 72 minutes, puis le
noyau a refusé le rapport (« score de mutation present sans aucune couverture de surface »,
`verifier_regle_conjointe`). La règle ne dépend que des pans demandés : elle se juge avant le
premier pan, et le refus nomme le pan à ajouter. La fixture ROUGE est le lancement refusé sans
qu'aucun pan ait tourné ; la fixture VERTE est le lancement qui porte une surface (autre pan, ou
outil à racine plate qui publie la sienne) et qui n'est pas refusé.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from forge_tests import __main__ as cli
from forge_tests.adaptateurs import REGISTRE, mutation
from forge_tests.noyau import RapportRefuse, verifier_regle_conjointe_au_lancement


def _ecrire(racine: Path, relatif: str, contenu: str) -> None:
    chemin = racine / relatif
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(contenu, encoding="utf-8")


def _projet_a_paquet(racine: Path) -> Path:
    _ecrire(racine, "backend/app/__init__.py", "")
    _ecrire(racine, "backend/app/service.py", "def f(a, b):\n    return a + b\n")
    _ecrire(racine, "backend/tests/test_service.py", "def test_f():\n    assert True\n")
    return racine


def _outil_plat(racine: Path) -> Path:
    _ecrire(racine, "compteur.py", "def f(a, b):\n    return a + b\n")
    _ecrire(racine, "tests/test_compteur.py", "def test_f():\n    assert True\n")
    return racine


@pytest.fixture
def aucun_pan_ne_tourne(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Remplace chaque pan par un témoin qui note son passage : le refus doit les précéder."""
    appels: list[str] = []

    def _faux(nom: str, module: object):
        class _Pan:
            PAN = module.PAN
            if hasattr(module, "surface_propre"):
                surface_propre = staticmethod(module.surface_propre)

            @staticmethod
            def analyser(cible: Path):
                appels.append(nom)
                raise AssertionError(f"le pan {nom} a tourné avant le refus")

        return _Pan

    monkeypatch.setattr(cli, "REGISTRE", {n: _faux(n, m) for n, m in REGISTRE.items()})
    return appels


# --- ROUGE : refusé au lancement, avant tout pan -----------------------------------------------
def test_rouge_la_mutation_seule_sur_un_projet_a_paquet_est_refusee_avant_tout_pan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, aucun_pan_ne_tourne: list[str]
) -> None:
    monkeypatch.setenv("FORGE_TESTS_MUTATION", "1")
    cible = _projet_a_paquet(tmp_path / "produit")
    with pytest.raises(RapportRefuse) as refus:
        cli.analyser(cible, ["back"])
    assert aucun_pan_ne_tourne == []
    assert "back" in str(refus.value)
    assert "--pans" in str(refus.value) and "api" in str(refus.value)


def test_rouge_la_cli_publie_le_refus_sans_avoir_lance_de_pan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, aucun_pan_ne_tourne: list[str], capsys
) -> None:
    monkeypatch.setenv("FORGE_TESTS_MUTATION", "1")
    cible = _projet_a_paquet(tmp_path / "produit")
    code = cli.main([str(cible), "--pans", "back", "--json"])
    assert code == cli.SORTIE_ERREUR
    assert '"verdict": "REFUSE"' in capsys.readouterr().out
    assert aucun_pan_ne_tourne == []


def test_rouge_le_noyau_refuse_une_mutation_sans_porteur_de_surface() -> None:
    with pytest.raises(RapportRefuse, match="back"):
        verifier_regle_conjointe_au_lancement(["back"], [])


# --- VERT : une surface est portée, le lancement n'est pas refusé -------------------------------
def test_vert_un_autre_pan_retenu_porte_la_surface(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, aucun_pan_ne_tourne: list[str]
) -> None:
    """Le refus ne tombe pas : le premier pan lancé est bien joué (le témoin le fait échouer)."""
    monkeypatch.setenv("FORGE_TESTS_MUTATION", "1")
    cible = _projet_a_paquet(tmp_path / "produit")
    with pytest.raises(AssertionError, match="a tourné avant le refus"):
        cli.analyser(cible, ["back", "api"])
    assert aucun_pan_ne_tourne != []


def test_vert_un_outil_a_racine_plate_publie_sa_propre_surface(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, aucun_pan_ne_tourne: list[str]
) -> None:
    monkeypatch.setenv("FORGE_TESTS_MUTATION", "1")
    cible = _outil_plat(tmp_path / "outil")
    assert mutation.surface_propre(cible) is True
    with pytest.raises(AssertionError, match="a tourné avant le refus"):
        cli.analyser(cible, ["back"])
    assert aucun_pan_ne_tourne == ["mutation-python"]


def test_vert_sans_pan_de_mutation_retenu_la_regle_ne_s_applique_pas() -> None:
    verifier_regle_conjointe_au_lancement([], [])
    verifier_regle_conjointe_au_lancement([], ["api"])
    verifier_regle_conjointe_au_lancement(["back"], ["api"])


def test_un_projet_a_paquet_ne_publie_pas_de_surface_propre(tmp_path: Path) -> None:
    assert mutation.surface_propre(_projet_a_paquet(tmp_path / "produit")) is False

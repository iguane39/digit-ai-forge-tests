"""TF-3024 — une suite de référence réduite par `PYTEST_ADDOPTS` se déclare au rapport de mutation.

Le 01/12/2026, un produit dont la suite dépassait le délai de 600 s a obtenu sa campagne avec
`PYTEST_ADDOPTS=--ignore=tests/e2e` et `FORGE_TESTS_MUTATION_CIBLAGE=1` : 126 mutants en 100 min,
score 0,9603. Le contournement est licite ; le score ne vaut alors que pour la suite réduite, et
le rapport doit le dire. Le délai est réglable depuis TF-2973 (`FORGE_TESTS_MUTATION_DELAI_S`).
La fixture ROUGE est la campagne réduite dont le rapport se taisait ; la VERTE, la campagne
complète, qui ne porte aucune mention de réduction.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from forge_tests.adaptateurs import mutation

RACINE = Path(__file__).resolve().parent.parent
VENV_DU_BANC = RACINE / "fixtures" / "banc-vert" / "backend" / ".venv" / "Scripts" / "python.exe"


@pytest.mark.parametrize(
    "options",
    ["--ignore=tests/e2e", "-q --ignore tests/e2e", "--deselect tests/a.py::t", "-k rapide",
     "-m 'not lent'", "--ignore-glob=tests/e2e/*"],
)
def test_rouge_une_option_qui_reduit_la_suite_est_reconnue(
    monkeypatch: pytest.MonkeyPatch, options: str
) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", options)
    assert mutation.suite_reduite() == options


@pytest.mark.parametrize("options", ["", "  ", "-q", "--maxfail=1", "-p no:cacheprovider", "-vv"])
def test_vert_une_option_qui_ne_reduit_pas_la_suite_n_est_pas_declaree(
    monkeypatch: pytest.MonkeyPatch, options: str
) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", options)
    assert mutation.suite_reduite() is None


def test_vert_sans_la_variable_aucune_reduction(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    assert mutation.suite_reduite() is None


def _outil_plat_avec_suite_lente(racine: Path, avec_e2e_rouge: bool = True) -> Path:
    """Un outil dont la suite `tests/e2e` est rouge : seule une suite RÉDUITE est verte."""
    racine.mkdir(parents=True)
    (racine / "compteur.py").write_text(
        "def compter(valeurs):\n    total = 0\n    for v in valeurs:\n        total += v\n"
        "    return total\n",
        encoding="utf-8",
    )
    (racine / "tests").mkdir(parents=True, exist_ok=True)
    (racine / "tests" / "test_compteur.py").write_text(
        "from compteur import compter\n\n\ndef test_compter():\n    assert compter([1, 2]) == 3\n",
        encoding="utf-8",
    )
    if avec_e2e_rouge:
        (racine / "tests" / "e2e").mkdir()
        (racine / "tests" / "e2e" / "test_lent.py").write_text(
            "def test_lent():\n    assert False, 'suite e2e hors de portée du délai'\n",
            encoding="utf-8",
        )
    return racine


@pytest.mark.skipif(
    not VENV_DU_BANC.is_file(),
    reason=f"interpréteur portant coverage et pytest absent ({VENV_DU_BANC})",
)
class TestCampagneReelle:
    def _jouer(self, cible: Path, monkeypatch: pytest.MonkeyPatch, options: str | None):
        monkeypatch.setenv("FORGE_TESTS_PYTHON", str(VENV_DU_BANC))
        monkeypatch.setenv("FORGE_TESTS_MUTATION", "1")
        monkeypatch.setattr(sys, "argv", ["forge-tests"])
        if options is None:
            monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
        else:
            monkeypatch.setenv("PYTEST_ADDOPTS", options)
        return mutation.analyser(cible)

    def test_rouge_la_campagne_reduite_dit_que_la_suite_a_ete_reduite(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cible = _outil_plat_avec_suite_lente(tmp_path / "outil")
        sortie = self._jouer(cible, monkeypatch, "--ignore=tests/e2e")
        assert sortie.mutation and sortie.mutation.get("mutants_viables"), " ".join(sortie.non_juge)
        assert sortie.mutation["suite_reference_reduite"] == "--ignore=tests/e2e"
        mention = [ligne for ligne in sortie.non_juge if "SUITE DE RÉFÉRENCE RÉDUITE" in ligne]
        assert len(mention) == 1 and "PYTEST_ADDOPTS=--ignore=tests/e2e" in mention[0]

    def test_vert_la_suite_complete_ne_porte_aucune_mention(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Une campagne réelle sur une suite complète et verte : aucune réduction n'est déclarée."""
        cible = _outil_plat_avec_suite_lente(tmp_path / "outil", avec_e2e_rouge=False)
        sortie = self._jouer(cible, monkeypatch, None)
        assert sortie.mutation and sortie.mutation.get("mutants_viables"), " ".join(sortie.non_juge)
        assert sortie.mutation["suite_reference_reduite"] is None
        assert not [ligne for ligne in sortie.non_juge if "RÉDUITE" in ligne]

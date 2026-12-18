"""TF-3268 — la durée d'un audit s'annonce au lancement, avant le premier pan.

Le 17/12/2026, sur un produit React 16 + .NET Framework, `python -m forge_tests <racine>` a annoncé
24 pans à 0,1 pan/min (~236 min) sans le dire d'avance : la cadence n'est connue qu'après un pan
fini. La session a arrêté l'audit et l'a relancé avec `--pans front interface` (~17 min).

La décision (R-58, « A20 » du 18/12/2026) : annoncer la durée estimée au lancement ; au-delà de
30 minutes estimées, proposer des pans tirés du périmètre du projet ; présenter `--pans` au README
comme la voie normale d'une recette ciblée. La fixture ROUGE est un audit dont le premier pan
échoue : l'annonce doit être déjà écrite sur stderr (« avant le premier pan »). Les pans sont des
témoins qui n'exécutent rien (même patron que TF-3023).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from forge_tests import __main__ as cli

RACINE = Path(__file__).resolve().parent.parent


def _pan(nom: str, *, sans_objet: object = "absent") -> type:
    """Un pan témoin : il note son passage et échoue, l'annonce doit donc le PRÉCÉDER.

    `sans_objet` : « absent » = l'adaptateur n'a pas de `sans_objet` ; None = périmètre présent ;
    une chaîne = preuve positive d'absence de périmètre.
    """

    class _Pan:
        PAN = nom

        @staticmethod
        def analyser(cible: Path) -> object:
            raise AssertionError(f"le pan {nom} a tourné")

    if sans_objet != "absent":
        _Pan.sans_objet = staticmethod(lambda cible: sans_objet)  # type: ignore[attr-defined]
    return _Pan


def _registre(monkeypatch: pytest.MonkeyPatch, pans: dict[str, type]) -> None:
    monkeypatch.setattr(cli, "REGISTRE", pans)


def _lancer(cible: Path, capsys: pytest.CaptureFixture[str], pans: list[str] | None = None) -> str:
    """Joue l'audit jusqu'au premier pan (qui échoue) et rend ce qui est parti sur stderr."""
    with pytest.raises(AssertionError, match="a tourné"):
        cli.analyser(cible, pans)
    return capsys.readouterr().err


@pytest.fixture(autouse=True)
def _environnement_isole(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "environ", dict(os.environ))


def _minutes_de_reference() -> float:
    from forge_tests.annonce_duree import CADENCE_DE_REFERENCE

    return float(CADENCE_DE_REFERENCE["minutes_par_pan"])


def _seuil() -> int:
    from forge_tests.annonce_duree import SEUIL_PROPOSITION_MIN

    return SEUIL_PROPOSITION_MIN


# --- ROUGE : l'annonce précède le premier pan -------------------------------------------------
def test_rouge_la_duree_estimee_est_annoncee_avant_le_premier_pan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _registre(monkeypatch, {f"p{i}": _pan(f"p{i}") for i in range(2)})
    erreur = _lancer(tmp_path, capsys)
    ligne = re.search(
        r"Durée estimée de l'audit : 2 pan\(s\) .*= ~(\d+) min, fin vers \d\d:\d\d", erreur
    )
    assert ligne,f"aucune durée estimée avant le premier pan ; stderr :\n{erreur}"
    assert int(ligne.group(1)) == round(2 * _minutes_de_reference())


def test_rouge_la_duree_est_celle_des_seuls_pans_demandes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--pans front interface` : 2 pans annoncés, pas les 6 du registre."""
    _registre(monkeypatch, {n: _pan(n) for n in ("front", "interface", "a", "b", "c", "d")})
    erreur = _lancer(tmp_path, capsys, ["front", "interface"])
    assert "Durée estimée de l'audit : 2 pan(s)" in erreur


def test_rouge_au_dela_du_seuil_l_annonce_propose_les_pans_du_perimetre(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pans = {
        "front": _pan("front", sans_objet=None),
        "dotnet": _pan("dotnet", sans_objet=None),
        "workers": _pan("workers", sans_objet="aucun Worker Cloudflare sous la racine"),
        "securite": _pan("securite"),  # pas de `sans_objet` : non décidable sans jouer le pan
    }
    # assez de pans pour que l'estimation dépasse STRICTEMENT le seuil
    manque = int(_seuil() // _minutes_de_reference()) + 1 - len(pans)
    pans.update({f"x{i}": _pan(f"x{i}", sans_objet="absent du projet") for i in range(manque)})
    _registre(monkeypatch, pans)
    erreur = _lancer(tmp_path, capsys)
    assert "--pans front dotnet`" in erreur, erreur
    assert "workers" in erreur and "sans objet" in erreur
    assert "NON décidable" in erreur and "securite" in erreur
    # un pan sans objet ou non décidable n'est pas proposé comme périmètre présent
    proposition = next(
        ligne for ligne in erreur.splitlines() if "--pans" in ligne and "uv run" in ligne
    )
    assert "workers" not in proposition and "securite" not in proposition


# --- VERT : jusqu'au seuil, l'annonce ne propose rien ------------------------------------------
def test_vert_jusqu_au_seuil_aucune_proposition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exactement 30 minutes estimées : « au-delà de 30 », donc rien à proposer."""
    nombre = int(_seuil() // _minutes_de_reference())
    _registre(monkeypatch, {f"p{i}": _pan(f"p{i}", sans_objet=None) for i in range(nombre)})
    erreur = _lancer(tmp_path, capsys)
    assert f"Durée estimée de l'audit : {nombre} pan(s)" in erreur
    assert f"= ~{round(nombre * _minutes_de_reference())} min" in erreur
    assert "uv run python -m forge_tests" not in erreur


def test_vert_l_annonce_n_ecrit_rien_sur_stdout_et_garde_le_json_pur(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """L'annonce part sur stderr : `--json` doit rester parsable par un appelant machine."""
    class _Vide:
        PAN = "vide"

        @staticmethod
        def analyser(cible: Path) -> object:
            from forge_tests.noyau import SortieAdaptateur

            return SortieAdaptateur("vide", "vide", str(cible), "SKIP")

    _registre(monkeypatch, {"vide": _Vide})
    cli.main([str(tmp_path), "--pans", "vide", "--json", "--sans-dashboard"])
    sorties = capsys.readouterr()
    assert "Durée estimée de l'audit" in sorties.err
    assert "Durée estimée" not in sorties.out
    json.loads(sorties.out)


# --- La documentation présente `--pans` comme la voie normale d'une recette ciblée --------------
def test_rouge_le_readme_presente_pans_comme_la_voie_normale_d_une_recette_ciblee() -> None:
    texte = (RACINE / "README.md").read_text(encoding="utf-8")
    assert "voie normale d'une recette ciblée" in texte
    assert "Durée estimée de l'audit" in texte  # le README cite ce que l'audit annonce
    assert "--pans front interface" in texte  # l'exemple du 17/12/2026

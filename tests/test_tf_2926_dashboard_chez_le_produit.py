"""TF-2926 — le dashboard de tests s écrit chez le produit, à chaque audit.

Consigne du porteur du 30/11/2026 : « Le fichier n'est pas au bon endroit, il devrait être dans
le dossier de chaque projet, pas dans le dossier de la forge. » Constat du même jour : les
dashboards de deux produits vivaient sous `digit-ai-forge-tests/output/<produit>-livrables/`, et
un troisième produit avait 3 rapports d audit et aucun dashboard, parce que ses audits avaient
été joués sans `--livrables`.

Le contrat :
  · le dashboard s écrit dans `<projet>/output/`, jamais dans le dossier `--livrables` ;
  · il s écrit à chaque audit, avec ou sans `--livrables` ; `--sans-dashboard` l écarte ;
  · les cahiers et le jeu de données restent HORS du projet (G-1) ;
  · `--depuis <rapport.json>` dérive le dashboard d un audit déjà joué, daté du jour du rapport,
    sans rien mesurer.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from forge_tests import __main__ as cli

_RAPPORT_VERT = {
    "adaptateurs": [],
    "couverture_par_pan": {},
    "mutation": {},
    "seuils": {},
    "modules": [],
    "pans_non_couverts": [],
    "pans_sans_objet": [],
    "motifs_non_couverture": {},
    "bandes_de_risque": {"critique": 0, "standard": 0, "differe": 0, "non_cote": 0},
    "findings": [],
    "non_testables": [],
    "actions": [],
    "non_juge": [],
    "essais": {"cas": [], "totaux": {}, "signales": [], "fourni": False},
    "verdict": "PASS",
}


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cible = tmp_path / "produit"
    (cible / "app").mkdir(parents=True)
    (cible / "app" / "main.py").write_text("X = 1\n", encoding="utf-8")
    monkeypatch.setattr(cli, "analyser", lambda c, pans=None: dict(_RAPPORT_VERT))
    monkeypatch.setattr("forge_tests.declarations.appliquer", lambda rapport, cible, **_: None)
    monkeypatch.setenv("FORGE_TESTS_PRODUIT", "Produit-99")
    return cible


def _dashboards(dossier: Path) -> list[Path]:
    return sorted(dossier.glob("Produit-99 - Dashboard tests - *.html"))


def test_audit_sans_livrables_ecrit_le_dashboard_dans_output_du_projet(
    projet: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main([str(projet), "--json"])
    err = capsys.readouterr().err
    assert code == cli.SORTIE_OK, err
    dashboards = _dashboards(projet / "output")
    assert len(dashboards) == 1
    # Seul le dashboard entre dans le projet.
    assert [p.name for p in (projet / "output").iterdir()] == [dashboards[0].name]


def test_avec_livrables_les_cahiers_restent_hors_projet_et_le_dashboard_va_chez_le_produit(
    projet: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    depot = tmp_path / "depot"
    code = cli.main([str(projet), "--json", "--livrables", str(depot)])
    err = capsys.readouterr().err
    assert code == cli.SORTIE_OK, err
    assert len(_dashboards(projet / "output")) == 1
    assert not list(depot.glob("*Dashboard tests*"))
    noms = sorted(p.name for p in depot.iterdir())
    assert any("Cahier de tests fonctionnels" in n for n in noms)
    assert any("Cahier de tests techniques" in n for n in noms)
    assert any("Jeu de donnees de tests" in n for n in noms)


def test_sans_dashboard_rien_n_est_ecrit_dans_le_projet(
    projet: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main([str(projet), "--json", "--sans-dashboard"])
    capsys.readouterr()
    assert code == cli.SORTIE_OK
    assert not (projet / "output").exists()


def test_deux_audits_le_meme_jour_prennent_deux_indices(
    projet: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main([str(projet), "--json"])
    cli.main([str(projet), "--json"])
    capsys.readouterr()
    noms = [p.name for p in _dashboards(projet / "output")]
    assert len(noms) == 2 and noms[0] != noms[1]


def test_livrables_dans_le_projet_reste_refuse_g1(
    projet: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main([str(projet), "--json", "--livrables", str(projet / "livrables")])
    capsys.readouterr()
    assert code == cli.SORTIE_REFUS_G1
    assert not (projet / "livrables").exists()


def test_depuis_derive_le_dashboard_date_du_jour_du_rapport_sans_mesurer(
    projet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def interdit(*_a, **_k):
        raise AssertionError("--depuis ne doit rien mesurer")

    monkeypatch.setattr(cli, "analyser", interdit)
    rapport = tmp_path / "rapport-20261113.json"
    rapport.write_text(
        json.dumps({**_RAPPORT_VERT, "genere_le": "2026-11-13T18:39:00+00:00"}),
        encoding="utf-8",
    )
    code = cli.main([str(projet), "--depuis", str(rapport)])
    err = capsys.readouterr().err
    assert code == cli.SORTIE_OK, err
    noms = [p.name for p in _dashboards(projet / "output")]
    assert noms == ["Produit-99 - Dashboard tests - 20261113a.html"]


def test_le_controle_du_jeu_ne_bloque_que_l_ecriture_du_jeu(
    projet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Sans --livrables le jeu n est pas écrit : son contrôle ne prive plus le produit de son
    dashboard (constat du 30/11/2026 : 4 produits sur 20 bloqués). Avec --livrables, le refus
    reste entier."""
    from forge_tests.livrables import jeux

    def refus(*_a, **_k):
        raise jeux.DonneeNonSynthetique(".jeux[0].cle : valeur de configuration")

    monkeypatch.setattr(jeux, "verifier", refus)
    code = cli.main([str(projet), "--json"])
    err = capsys.readouterr().err
    assert code == cli.SORTIE_OK, err
    assert len(_dashboards(projet / "output")) == 1

    code = cli.main([str(projet), "--json", "--livrables", str(tmp_path / "depot")])
    err = capsys.readouterr().err
    assert code == cli.SORTIE_ERREUR
    assert "DonneeNonSynthetique" in err


def test_depuis_refuse_un_rapport_de_refus(
    projet: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rapport = tmp_path / "refus.json"
    rapport.write_text(json.dumps({"verdict": "REFUSE", "motif": "x"}), encoding="utf-8")
    code = cli.main([str(projet), "--depuis", str(rapport)])
    capsys.readouterr()
    assert code == cli.SORTIE_ERREUR
    assert not (projet / "output").exists()

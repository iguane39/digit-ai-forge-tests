"""TF-3087 — `--sortie` n'écrase jamais un rapport écrit le même jour.

Fait remonté (Produit-82, RT-147, 05/12/2026). Deux sessions d'un même produit ont écrit chacune
`rapport-20261205.json` : la seconde a remplacé la mesure de la première sans rien dire, et
l'avance de main aurait écrasé le fichier non suivi. Un audit coûte des dizaines de minutes.

La voie retenue est le REFUS, avant la mesure, avec le nom libre suivant dans le message :

  1. le fichier existe et date d'aujourd'hui : refus (exit 2, message de `parser.error`) AVANT
     tout audit, le fichier est intact, et le message propose `rapport-20261205b.json` (le
     suffixe de lettre du pilot, la première lettre libre) ;
  2. le fichier est d'un autre jour : écrasé comme avant (un `rapport.json` relancé chaque nuit
     reste un cas licite) ;
  3. le fichier apparaît PENDANT la mesure (la seconde session qui termine) : la mesure ne se
     perd pas et ne remplace rien, elle s'écrit sous le nom libre suivant, dit sur stderr, et
     les livrables dérivés suivent ce nom.

Choisir d'écrire sous le nom suivant dès le lancement aurait donné à l'opérateur un fichier qu'il
n'a pas demandé : un script qui lit ensuite `--sortie` lirait la mesure de l'AUTRE session.
"""

from __future__ import annotations

import os
import time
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
def appels() -> list[int]:
    """Un élément par audit joué."""
    return []


@pytest.fixture
def projet(tmp_path, monkeypatch, appels):
    """Un projet audité dont la mesure est figée (l'audit réel n'est pas l'objet ici)."""
    cible = tmp_path / "produit"
    (cible / "app").mkdir(parents=True)
    (cible / "app" / "main.py").write_text("X = 1\n", encoding="utf-8")

    def mesure(c, pans=None):
        appels.append(1)
        return dict(_RAPPORT_VERT)

    monkeypatch.setattr(cli, "analyser", mesure)
    monkeypatch.setattr("forge_tests.declarations.appliquer", lambda rapport, cible, **_: None)
    return cible


def _lancer(projet: Path, sortie: Path):
    return cli.main([str(projet), "--json", "--sans-dashboard", "--sortie", str(sortie)])


def _vieillir(chemin: Path, jours: int = 2) -> None:
    ancien = time.time() - jours * 86400
    os.utime(chemin, (ancien, ancien))


class TestRefusAvantLaMesure:
    def test_un_rapport_du_jour_n_est_pas_ecrase(self, projet, tmp_path, capsys):
        sortie = tmp_path / "rapport-20261205.json"
        sortie.write_text("MESURE DE LA PREMIERE SESSION", encoding="utf-8")
        with pytest.raises(SystemExit) as sortie_code:
            _lancer(projet, sortie)
        # ROUGE avant la correction : la mesure s'écrivait par-dessus, exit 0.
        assert sortie_code.value.code == 2
        assert sortie.read_text(encoding="utf-8") == "MESURE DE LA PREMIERE SESSION"

    def test_le_refus_precede_la_mesure(self, projet, tmp_path, appels):
        sortie = tmp_path / "rapport-20261205.json"
        sortie.write_text("x", encoding="utf-8")
        with pytest.raises(SystemExit):
            _lancer(projet, sortie)
        assert appels == []  # aucun audit joué pour rien

    def test_le_message_nomme_le_fichier_et_le_nom_libre_suivant(self, projet, tmp_path, capsys):
        sortie = tmp_path / "rapport-20261205.json"
        sortie.write_text("x", encoding="utf-8")
        with pytest.raises(SystemExit):
            _lancer(projet, sortie)
        err = capsys.readouterr().err
        assert "TF-3087" in err
        assert "rapport-20261205b.json" in err

    def test_la_proposition_saute_les_lettres_prises(self, projet, tmp_path, capsys):
        for nom in ("rapport-20261205.json", "rapport-20261205b.json"):
            (tmp_path / nom).write_text("x", encoding="utf-8")
        with pytest.raises(SystemExit):
            _lancer(projet, tmp_path / "rapport-20261205.json")
        err = capsys.readouterr().err
        assert "rapport-20261205c.json" in err
        assert "rapport-20261205b.json" not in err.replace("rapport-20261205c.json", "")

    def test_le_remede_propose_passe(self, projet, tmp_path, capsys):
        """Jouer le remède recommandé : relancer sous le nom proposé réussit."""
        (tmp_path / "rapport-20261205.json").write_text("x", encoding="utf-8")
        with pytest.raises(SystemExit):
            _lancer(projet, tmp_path / "rapport-20261205.json")
        capsys.readouterr()
        proposee = tmp_path / "rapport-20261205b.json"
        assert _lancer(projet, proposee) == cli.SORTIE_OK
        assert proposee.is_file()

    def test_un_nom_sans_date_recoit_un_suffixe_lisible(self, tmp_path):
        (tmp_path / "rapport.json").write_text("x", encoding="utf-8")
        assert cli._nom_suivant(tmp_path / "rapport.json") == tmp_path / "rapport-b.json"
        assert (
            cli._nom_suivant(tmp_path / "rapport-20261205b.json")
            == tmp_path / "rapport-20261205c.json"
        )


class TestCeQuiReste:
    def test_un_fichier_absent_s_ecrit(self, projet, tmp_path):
        sortie = tmp_path / "dossier" / "rapport-20261205.json"
        assert _lancer(projet, sortie) == cli.SORTIE_OK
        assert sortie.is_file()

    def test_un_rapport_d_un_autre_jour_est_remplace_comme_avant(self, projet, tmp_path):
        sortie = tmp_path / "rapport.json"
        sortie.write_text("VIEUX", encoding="utf-8")
        _vieillir(sortie)
        assert _lancer(projet, sortie) == cli.SORTIE_OK
        assert '"verdict": "PASS"' in sortie.read_text(encoding="utf-8")

    def test_depuis_ne_mesure_rien_et_n_est_pas_refuse(self, projet, tmp_path):
        """`--depuis` dérive des livrables : il n'écrit pas de rapport, `--sortie` n'y sert pas."""
        sortie = tmp_path / "rapport-20261205.json"
        sortie.write_text("x", encoding="utf-8")
        depuis = tmp_path / "ancien.json"
        depuis.write_text('{"findings": [], "verdict": "ERREUR"}', encoding="utf-8")
        code = cli.main(
            [
                str(projet), "--depuis", str(depuis),
                "--livrables", str(tmp_path / "propositions"), "--sortie", str(sortie),
            ]
        )
        assert code == cli.SORTIE_ERREUR  # « pas un rapport de mesure », pas un refus de sortie


class TestFichierApparuPendantLaMesure:
    def test_la_mesure_ne_remplace_rien_et_ne_se_perd_pas(
        self, projet, tmp_path, monkeypatch, capsys
    ):
        sortie = tmp_path / "rapport-20261205.json"

        def mesure_longue(c, pans=None):
            # l'autre session termine PENDANT notre audit
            sortie.write_text("MESURE DE L'AUTRE SESSION", encoding="utf-8")
            return dict(_RAPPORT_VERT)

        monkeypatch.setattr(cli, "analyser", mesure_longue)
        assert _lancer(projet, sortie) == cli.SORTIE_OK
        assert sortie.read_text(encoding="utf-8") == "MESURE DE L'AUTRE SESSION"
        suivante = tmp_path / "rapport-20261205b.json"
        assert '"verdict": "PASS"' in suivante.read_text(encoding="utf-8")
        assert "rapport-20261205b.json" in capsys.readouterr().err

    def test_les_livrables_suivent_le_nom_reellement_ecrit(
        self, projet, tmp_path, monkeypatch
    ):
        sortie = tmp_path / "rapport-20261205.json"
        noms: list[str | None] = []

        def mesure_longue(c, pans=None):
            sortie.write_text("AUTRE", encoding="utf-8")
            return dict(_RAPPORT_VERT)

        def livrables(args, rap, rapport_nom, **_kw):
            noms.append(rapport_nom)

        monkeypatch.setattr(cli, "analyser", mesure_longue)
        monkeypatch.setattr(cli, "_produire_livrables", livrables)
        _lancer(projet, sortie)
        assert noms == ["rapport-20261205b.json"]

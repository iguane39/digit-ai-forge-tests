"""TF-3011 (reste) — une contestation ancienne, sans `texte` ni `empreinte`, suit son constat.

Fait (Produit-82, 01/12/2026) : 20 des 27 contestations d'un produit visaient un identifiant
`fichier:ligne` absent du rapport suivant, parce que les lignes avaient bougé. Le premier volet
(commit 2960769) retrouve un constat déplacé pour dater sa nouveauté. Il restait les déclarations
écrites AVANT les champs `texte` et `empreinte` : elles ne portent aucun ancrage, et cinq constats
de même message les laissent ambiguës (TF-2664, test `rouge_sans_empreinte`).

Le rapport PRÉCÉDENT, lui, a servi chaque déclaration à une ligne précise et en a publié
l'empreinte (`nouveaute.empreinte_ligne` de chaque constat, `declarations.empreintes` des constats
de même message). Une déclaration sans empreinte la reprend de ce rapport : elle retrouve alors son
constat à travers les déplacements.

VERT : décalage de trois lignes, cinq constats de même message, cinq déclarations sans texte ni
empreinte, rapport précédent fourni : cinq constats restent contestés, chacun avec SA déclaration.
ROUGE : sans rapport précédent, ou quand le précédent n'a pas servi la déclaration, ou quand la
ligne a été réécrite, rien n'est deviné.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
from pathlib import Path

import pytest

from forge_tests import declarations

JOUR = dt.date(2026, 12, 6)
MESSAGE = "[sast] injection SQL : f-string dans execute()"
PREMIERE_LIGNE = 10
LIGNES_DE_CODE = [f'    c.execute(f"SELECT * FROM t{n} WHERE id={{x}}")' for n in range(5)]
LIGNES_AJOUTEES = ["# commit 1", "# commit 2", "# commit 3"]


def _source(racine: Path, ajoutees: list[str], code: list[str] | None = None) -> None:
    (racine / "app").mkdir(parents=True, exist_ok=True)
    haut = [f"# entete {n}" for n in range(PREMIERE_LIGNE - 1)]
    (racine / "app" / "requetes.py").write_text(
        "\n".join([*ajoutees, *haut, *(code or LIGNES_DE_CODE), "# fin"]) + "\n", encoding="utf-8"
    )


def _ecrire(racine: Path, lignes: list[dict]) -> None:
    preuve = racine / "tests" / "test_requetes.py"
    preuve.parent.mkdir(parents=True, exist_ok=True)
    preuve.write_text("def test_a():\n    pass\n", encoding="utf-8")
    dossier = racine / "forge"
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / "constats-contestes.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in lignes) + "\n", encoding="utf-8"
    )


def _ref(ligne: int) -> str:
    return f"securite:sast:app/requetes.py:{ligne}"


def _declarations_anciennes() -> list[dict]:
    """Écrites avant `texte` et `empreinte` : la clé du constat, rien d'autre pour l'ancrer."""
    return [
        {
            "constat": f"securite/{_ref(PREMIERE_LIGNE + rang)}",
            "motif": "conteste",
            "preuve": "tests/test_requetes.py",
            "par": "equipe-api",
            "date": "2026-11-16",
            "explication": f"ligne d'origine {PREMIERE_LIGNE + rang}",
        }
        for rang in range(len(LIGNES_DE_CODE))
    ]


def _findings(decalage: int) -> list[dict]:
    return [
        {
            "id": _ref(PREMIERE_LIGNE + rang + decalage),
            "pan": "securite",
            "classe": "securite",
            "localisation": f"app/requetes.py:{PREMIERE_LIGNE + rang + decalage}",
            "message": MESSAGE,
            "severite": "bloquant",
            "risque": 40,
        }
        for rang in range(len(LIGNES_DE_CODE))
    ]


def _rapport(findings: list[dict]) -> dict:
    return {
        "findings": findings,
        "bandes_de_risque": {"critique": 0, "standard": len(findings), "differe": 0,
                             "non_cote": 0},
        "actions": [],
        "verdict": "FAIL",
    }


def _ecartes(rapport: dict) -> int:
    return sum(1 for f in rapport["findings"] if declarations.est_ecarte(f))


def _rapport_precedent(racine: Path) -> dict:
    """Le rapport publié avant le décalage : les cinq constats sont servis, leur ligne publiée."""
    _source(racine, [])
    _ecrire(racine, _declarations_anciennes())
    precedent = declarations.appliquer(_rapport(_findings(decalage=0)), racine, JOUR)
    assert _ecartes(precedent) == 5
    # `nouveaute.empreinte_ligne` : ce que `nouveaute.dater` publie pour chaque constat.
    for finding in precedent["findings"]:
        ligne = int(finding["localisation"].rsplit(":", 1)[1])
        finding["nouveaute"] = {
            "origine": "deja_present",
            "empreinte_ligne": declarations.empreinte_de_ligne(
                LIGNES_DE_CODE[ligne - PREMIERE_LIGNE]
            ),
        }
    return precedent


def _apres_le_decalage(racine: Path, precedent: dict | None, code: list[str] | None = None) -> dict:
    _source(racine, LIGNES_AJOUTEES, code)
    return declarations.appliquer(_rapport(_findings(decalage=3)), racine, JOUR, precedent)


# --- VERT : l'empreinte publiée au rapport précédent ancre la déclaration ------------------------


def test_vert_cinq_contestations_anciennes_suivent_leur_constat_apres_un_decalage(
    tmp_path: Path,
) -> None:
    precedent = _rapport_precedent(tmp_path)

    rapport = _apres_le_decalage(tmp_path, precedent)

    assert _ecartes(rapport) == 5
    assert rapport["declarations"]["inconnues"] == []
    assert rapport["declarations"]["ambigues"] == {}
    # Chaque constat porte SA déclaration, pas celle d'un voisin dont la clé existe encore.
    for rang, finding in enumerate(rapport["findings"]):
        origine = PREMIERE_LIGNE + rang
        assert finding["declaration"]["explication"] == f"ligne d'origine {origine}", finding["id"]
        assert finding["declaration"]["ancrage"] == "empreinte-du-rapport-precedent"


def test_vert_le_rapport_dit_les_empreintes_reprises_du_precedent(tmp_path: Path) -> None:
    precedent = _rapport_precedent(tmp_path)

    rapport = _apres_le_decalage(tmp_path, precedent)

    assert rapport["declarations"]["epinglees"] == {
        f"securite/{_ref(PREMIERE_LIGNE + rang)}": declarations.empreinte_de_ligne(code)
        for rang, code in enumerate(LIGNES_DE_CODE)
    }
    (premiere, *_) = rapport["declarations"]["rapprochees"]
    assert "empreinte" in premiere["a_faire"] and premiere["ancrage"] == (
        "empreinte-du-rapport-precedent"
    )


def test_vert_une_empreinte_publiee_par_le_seul_message_suffit(tmp_path: Path) -> None:
    """Le précédent d'avant TF-3011 ne publie que `declarations.empreintes` (constats de même
    message) : c'est la seconde source, et elle suffit."""
    precedent = _rapport_precedent(tmp_path)
    for finding in precedent["findings"]:
        finding.pop("nouveaute")

    rapport = _apres_le_decalage(tmp_path, precedent)

    assert _ecartes(rapport) == 5
    assert rapport["declarations"]["ambigues"] == {}


def test_vert_sans_decalage_la_jointure_exacte_reste_la_regle(tmp_path: Path) -> None:
    precedent = _rapport_precedent(tmp_path)

    rapport = declarations.appliquer(_rapport(_findings(decalage=0)), tmp_path, JOUR, precedent)

    assert _ecartes(rapport) == 5
    assert rapport["declarations"]["rapprochees"] == []
    assert rapport["declarations"]["inconnues"] == []


# --- ROUGE : sans rapport précédent qui l'établisse, rien n'est deviné ----------------------------


def test_rouge_sans_rapport_precedent_les_cinq_restent_ambigues(tmp_path: Path) -> None:
    """L'état d'avant : la même déclaration ancienne, le même décalage, aucun précédent."""
    _rapport_precedent(tmp_path)

    rapport = _apres_le_decalage(tmp_path, None)

    assert _ecartes(rapport) < 5
    assert rapport["declarations"]["compte"]["inconnues"] == 3
    assert rapport["declarations"]["epinglees"] == {}


def test_rouge_un_precedent_qui_n_a_pas_servi_la_declaration_ne_l_ancre_pas(
    tmp_path: Path,
) -> None:
    """La déclaration est postérieure au rapport précédent : il ne dit rien de sa ligne."""
    precedent = _rapport_precedent(tmp_path)
    for finding in precedent["findings"]:
        finding.pop("declaration")

    rapport = _apres_le_decalage(tmp_path, precedent)

    assert _ecartes(rapport) < 5
    assert rapport["declarations"]["epinglees"] == {}


def test_rouge_une_ligne_reecrite_ne_se_suit_pas(tmp_path: Path) -> None:
    """Le code de la troisième déclaration a été réécrit : son empreinte ne se retrouve plus. Elle
    reste sans constat et nommée ; aucun voisin de même message n'est contesté à sa place."""
    precedent = _rapport_precedent(tmp_path)
    reecrit = [*LIGNES_DE_CODE[:2], "    c.execute(requete_preparee)", *LIGNES_DE_CODE[3:]]

    rapport = _apres_le_decalage(tmp_path, precedent, reecrit)

    assert _ecartes(rapport) == 4
    assert rapport["declarations"]["inconnues"] == [f"securite/{_ref(12)}"]
    assert not any(f["id"] == _ref(15) and "declaration" in f for f in rapport["findings"])


def test_rouge_l_empreinte_ecrite_par_le_projet_prime_sur_celle_du_precedent(
    tmp_path: Path,
) -> None:
    precedent = _rapport_precedent(tmp_path)
    anciennes = _declarations_anciennes()
    anciennes[0]["empreinte"] = declarations.empreinte_de_ligne("    c.execute(autre_ligne)")
    _ecrire(tmp_path, anciennes)

    rapport = _apres_le_decalage(tmp_path, copy.deepcopy(precedent))

    assert _ecartes(rapport) == 4
    assert f"securite/{_ref(PREMIERE_LIGNE)}" in rapport["declarations"]["inconnues"]
    assert f"securite/{_ref(PREMIERE_LIGNE)}" not in rapport["declarations"]["epinglees"]


def test_vert_la_ligne_de_commande_donne_le_precedent_aux_declarations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le câblage : `--precedent` est lu AVANT l'application des déclarations, pas après."""
    from forge_tests import __main__ as cli

    precedent = _rapport_precedent(tmp_path)
    precedent_fichier = tmp_path / "precedent.json"
    precedent_fichier.write_text(json.dumps(precedent), encoding="utf-8")
    _source(tmp_path, LIGNES_AJOUTEES)
    sortie = tmp_path / "rapport.json"
    monkeypatch.setattr(cli, "analyser", lambda _cible, _pans=None: _rapport(_findings(decalage=3)))

    cli.main([str(tmp_path), "--json", "--sans-dashboard", "--precedent", str(precedent_fichier),
              "--sortie", str(sortie)])

    rapport = json.loads(sortie.read_text(encoding="utf-8"))
    assert sum(1 for f in rapport["findings"] if f.get("declaration")) == 5
    assert len(rapport["declarations"]["epinglees"]) == 5
    assert rapport["declarations"]["ambigues"] == {}


def test_rouge_un_precedent_illisible_ne_change_rien(tmp_path: Path) -> None:
    """Un rapport précédent qui n'est pas un rapport n'arrête rien et n'ancre rien."""
    _rapport_precedent(tmp_path)

    rapport = _apres_le_decalage(tmp_path, {"findings": "pas une liste", "declarations": 3})

    assert rapport["declarations"]["epinglees"] == {}

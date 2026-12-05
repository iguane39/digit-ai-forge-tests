"""TF-3011 — un constat dont la ligne a bougé n'est pas un constat neuf.

Fait (Produit-82, 01/12/2026) : 28 des 29 constats de sécurité comptés neufs par le code portaient
sur des lignes déjà jugées, et 20 des 27 contestations visaient un identifiant `fichier:ligne`
absent du rapport suivant, parce que les lignes avaient bougé. L'identifiant d'un constat porte son
numéro de ligne : un décalage le rend étranger au rapport précédent, et il se lit « neuf ».

Les constats se retrouvent désormais par fichier, règle (texte du message) et empreinte du texte de
leur ligne. Fixtures VERTES : la ligne a bougé, le constat reste « déjà présent ». Fixtures ROUGES :
la ligne a été réécrite, la règle diffère, ou le constat est en surnombre — il reste neuf.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from forge_tests import declarations
from forge_tests.nouveaute import DEJA_PRESENT, PAR_LA_REGLE, dater

PRECEDENT_LE = "2026-11-22T10:00:00+01:00"
ANCIEN_COMMIT = ("a" * 40, "2026-11-10T09:00:00+01:00")  # avant le rapport : « par la règle »


def _dater(rap: dict, cible: Path, precedent: dict) -> None:
    dater(
        rap, cible, precedent, None,
        dernier_commit=lambda _fichier: ANCIEN_COMMIT, modifie=lambda _fichier: False,
        maintenant=dt.datetime.fromisoformat("2026-12-01T10:00:00+01:00"),
    )


def _produit(tmp_path: Path, lignes: list[str]) -> Path:
    (tmp_path / "app").mkdir(parents=True, exist_ok=True)
    (tmp_path / "app" / "filtres.js").write_text("\n".join(lignes) + "\n", encoding="utf-8")
    return tmp_path


def _constat(ligne: int, regle: str = "incomplete-sanitization") -> dict:
    lieu = f"app/filtres.js:{ligne}"
    return {
        "id": f"securite:sast:{lieu}", "classe": "securite", "localisation": lieu,
        "message": f"[sast] semgrep {regle}", "severite": "bloquant", "risque": None,
        "pan": "securite",
    }


def _precedent(constats: list[dict], empreintes: dict[int, str] | None = None) -> dict:
    """Un rapport précédent ; `empreintes` : ce que la version qui l'a écrit publiait par ligne."""
    for constat in constats:
        ligne = int(constat["localisation"].rsplit(":", 1)[1])
        if empreintes and ligne in empreintes:
            constat["nouveaute"] = {"origine": DEJA_PRESENT, "empreinte_ligne": empreintes[ligne]}
    return {"findings": constats, "verdict": "FAIL", "genere_le": PRECEDENT_LE}


def _origines(rap: dict) -> list[str]:
    return [c["nouveaute"]["origine"] for c in rap["findings"]]


# --- VERT : la ligne a bougé, le constat n'est pas neuf ----------------------------------------
def test_vert_un_constat_decale_de_trois_lignes_n_est_pas_neuf(tmp_path: Path) -> None:
    cible = _produit(tmp_path, ["a", "b", "c", "d", "e", "f", "g"])
    rap = {"findings": [_constat(5)], "verdict": "FAIL"}

    _dater(rap, cible, _precedent([_constat(2)]))

    assert _origines(rap) == [DEJA_PRESENT]
    nouveaute = rap["findings"][0]["nouveaute"]
    assert nouveaute["deplace_depuis"] == "securite:sast:app/filtres.js:2"
    assert "la ligne a bougé" in nouveaute["motif"]
    assert rap["nouveaute"]["comptes"][DEJA_PRESENT] == 1


def test_vert_vingt_huit_constats_decales_restent_presents_et_un_seul_est_neuf(
    tmp_path: Path,
) -> None:
    """Le cas mesuré : tout a bougé de trois lignes, et UN constat est réellement neuf."""
    cible = _produit(tmp_path, [f"ligne {n}" for n in range(1, 61)])
    anciens = [_constat(n) for n in range(1, 29)]
    rap = {"findings": [_constat(n + 3) for n in range(1, 29)] + [_constat(40, "xss")],
           "verdict": "FAIL"}

    _dater(rap, cible, _precedent(anciens))

    assert rap["nouveaute"]["comptes"][DEJA_PRESENT] == 28
    assert _origines(rap)[-1] == PAR_LA_REGLE


def test_vert_l_empreinte_de_la_ligne_est_publiee_pour_chaque_constat(tmp_path: Path) -> None:
    cible = _produit(tmp_path, ["a", "  var x = y.replace(/a/, '')  ", "c"])
    rap = {"findings": [_constat(2)], "verdict": "FAIL"}

    _dater(rap, cible, _precedent([]))

    assert rap["findings"][0]["nouveaute"]["empreinte_ligne"] == declarations.empreinte_de_ligne(
        "var x = y.replace(/a/, '')"
    )


def test_vert_l_empreinte_identique_retrouve_le_constat_deplace(tmp_path: Path) -> None:
    cible = _produit(tmp_path, ["a", "b", "c", "var x = y.replace(/a/, '')"])
    empreinte = declarations.empreinte_de_ligne("var x = y.replace(/a/, '')")
    rap = {"findings": [_constat(4)], "verdict": "FAIL"}

    _dater(rap, cible, _precedent([_constat(1)], {1: empreinte}))

    assert _origines(rap) == [DEJA_PRESENT]


# --- ROUGE : ce qui est réellement neuf reste neuf ----------------------------------------------
def test_rouge_une_ligne_reecrite_reste_un_constat_neuf(tmp_path: Path) -> None:
    cible = _produit(tmp_path, ["a", "b", "c", "var x = z.replace(/b/, '')"])
    ancienne = declarations.empreinte_de_ligne("var x = y.replace(/a/, '')")
    rap = {"findings": [_constat(4)], "verdict": "FAIL"}

    _dater(rap, cible, _precedent([_constat(1)], {1: ancienne}))

    assert _origines(rap) == [PAR_LA_REGLE]
    assert "deplace_depuis" not in rap["findings"][0]["nouveaute"]


def test_rouge_une_autre_regle_au_meme_endroit_reste_neuve(tmp_path: Path) -> None:
    cible = _produit(tmp_path, ["a", "b", "c", "d", "e"])
    rap = {"findings": [_constat(5, "xss")], "verdict": "FAIL"}

    _dater(rap, cible, _precedent([_constat(2, "incomplete-sanitization")]))

    assert _origines(rap) == [PAR_LA_REGLE]


def test_rouge_un_constat_en_surnombre_reste_neuf(tmp_path: Path) -> None:
    """Un ancien constat n'absorbe qu'un seul constat déplacé : le second est neuf."""
    cible = _produit(tmp_path, [f"ligne {n}" for n in range(1, 11)])
    rap = {"findings": [_constat(6), _constat(9)], "verdict": "FAIL"}

    _dater(rap, cible, _precedent([_constat(2)]))

    assert sorted(_origines(rap)) == sorted([DEJA_PRESENT, PAR_LA_REGLE])


def test_rouge_un_ancien_constat_qui_garde_son_identifiant_n_absorbe_rien(tmp_path: Path) -> None:
    """Le constat resté en place est déjà présent par son identifiant ; le déplacé n'a plus
    d'ancêtre libre et reste neuf."""
    cible = _produit(tmp_path, [f"ligne {n}" for n in range(1, 11)])
    rap = {"findings": [_constat(2), _constat(8)], "verdict": "FAIL"}

    _dater(rap, cible, _precedent([_constat(2)]))

    assert _origines(rap) == [DEJA_PRESENT, PAR_LA_REGLE]

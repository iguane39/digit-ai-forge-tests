"""TF-2969 (RU-34) — le pan sécurité lit les constats d'un oracle quel que soit son verdict.

Fait (Produit-84, 01/12/2026, forge à c8728f2) : `securite.py` sautait la boucle des constats
dès que l'oracle ne rendait pas FAIL. `oracle-sast` ne rend FAIL que sur un constat bloquant :
sur `app.js` seul il rend `verdict: PASS` avec `warn=16`, et les 16 avertissements `innerHTML`
disparaissaient du rapport sans trace (RU-30, RU-33). Ils n'apparaissaient qu'au passage où un
bloquant voisin faisait rendre FAIL.

Correctif : les constats sont lus sur PASS comme sur FAIL. Le verdict de l'oracle ne décide plus
que de l'échec du pan : un constat d'un oracle qui rend PASS est `signale`, jamais bloquant.

Le `_lancer` est doublé : la recette ne dépend ni de semgrep installé ni du réseau.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from forge_tests.adaptateurs import securite


def _projet(tmp_path: Path) -> Path:
    projet = tmp_path / "produit"
    (projet / "app").mkdir(parents=True)
    (projet / "app" / "app.js").write_text(
        "".join(f"el{i}.innerHTML = valeur;\n" for i in range(20)), encoding="utf-8"
    )
    (projet / "main.py").write_text("x = 1\n", encoding="utf-8")
    (projet / "pyproject.toml").write_text(
        '[project]\nname = "p"\ndependencies = ["fastapi>=0.110"]\n', encoding="utf-8"
    )
    return projet


def _sast_rend(monkeypatch: pytest.MonkeyPatch, verdict: str, constats: list[tuple[str, int]],
               msg: str = "semgrep insecure-document-method (innerHTML)") -> None:
    """oracle-sast rend `verdict` avec un constat par (sévérité, ligne) ; les autres sont verts."""

    def _double(script: Path, cible: Path) -> dict:
        if Path(str(script)).name != "oracle-sast.mjs":
            return {"verdict": "PASS", "findings": [], "non_juge": []}
        lieu = Path(cible) / "app" / "app.js"
        return {
            "verdict": verdict,
            "findings": [
                {"sev": sev, "msg": msg, "where": f"{lieu}:{ligne}"} for sev, ligne in constats
            ],
            "non_juge": [],
        }

    monkeypatch.setattr(securite, "_lancer", _double)


def _sast(sortie: securite.SortieAdaptateur) -> list[securite.Finding]:
    return [f for f in sortie.findings if f.id.startswith("securite:sast:")]


# --- Sens vert : les avertissements d'un oracle PASS sont publiés ----------------------------


def test_les_16_avertissements_d_un_oracle_PASS_sont_publies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ROUGE avant correctif : 0 constat publié, l'oracle avait rendu PASS avec warn=16."""
    _sast_rend(monkeypatch, "PASS", [("warn", ligne) for ligne in range(1, 17)])

    sortie = securite.analyser(_projet(tmp_path))

    constats = _sast(sortie)
    assert len(constats) == 16, [f.id for f in sortie.findings]
    assert {f.severite for f in constats} == {"signale"}
    assert len({f.id for f in constats}) == 16, "un identifiant par ligne, aucun écrasé"
    assert all("app.js" in f.localisation for f in constats)
    assert sortie.verdict == "PASS", "des avertissements seuls ne font pas échouer le pan"


def test_un_constat_bloquant_d_un_oracle_PASS_est_signale_sans_faire_echouer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le verdict de l'oracle décide seul de l'échec : un « bloquant » qu'il n'a pas jugé
    bloquant se publie, signalé, au lieu d'être jeté."""
    _sast_rend(monkeypatch, "PASS", [("bloquant", 3)])

    sortie = securite.analyser(_projet(tmp_path))

    assert [f.severite for f in _sast(sortie)] == ["signale"]
    assert sortie.verdict == "PASS"


def test_un_constat_info_reste_ecarte_et_l_ecart_se_dit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TF-2965, TF-2968 : un constat écarté se publie avec son motif, jamais en silence."""
    _sast_rend(monkeypatch, "PASS", [("info", 1), ("info", 2)])

    sortie = securite.analyser(_projet(tmp_path))

    assert not _sast(sortie)
    dit = [n for n in sortie.non_juge if n.startswith("securite/sast : 2 constat(s)")]
    assert len(dit) == 1 and "info" in dit[0], sortie.non_juge


def test_aucune_ligne_d_ecart_quand_rien_n_est_ecarte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _sast_rend(monkeypatch, "PASS", [("warn", 1)])

    sortie = securite.analyser(_projet(tmp_path))

    assert not [n for n in sortie.non_juge if "« info »" in n], sortie.non_juge


# --- Sens rouge : un oracle FAIL garde son bloquant -------------------------------------------


def test_un_oracle_FAIL_garde_son_bloquant_et_publie_ses_avertissements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le passage du 30/11 : un bloquant voisin (le `new Function()` d'axe-core) et les 16
    avertissements. Le comportement de ce cas ne change pas."""
    _sast_rend(
        monkeypatch, "FAIL", [("bloquant", 17)] + [("warn", ligne) for ligne in range(1, 17)]
    )

    sortie = securite.analyser(_projet(tmp_path))

    severites = sorted(f.severite for f in _sast(sortie))
    assert severites == ["bloquant"] + ["signale"] * 16, severites
    assert sortie.verdict == "FAIL"


def test_le_meme_jeu_d_avertissements_publie_autant_sur_PASS_que_sur_FAIL(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RU-30 en une ligne : le nombre d'avertissements publiés ne dépend plus d'un bloquant
    voisin."""
    avertissements = [("warn", ligne) for ligne in range(1, 17)]
    _sast_rend(monkeypatch, "PASS", avertissements)
    sur_pass = {f.id for f in _sast(securite.analyser(_projet(tmp_path / "a")))}
    _sast_rend(monkeypatch, "FAIL", [("bloquant", 17), *avertissements])
    sur_fail = {
        f.id for f in _sast(securite.analyser(_projet(tmp_path / "b")))
        if f.severite == "signale"
    }

    assert len(sur_pass) == len(sur_fail) == 16

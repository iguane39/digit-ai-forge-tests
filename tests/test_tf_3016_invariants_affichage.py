"""TF-3016 — un invariant d affichage tiré d une demande du porteur se joue sur les pages servies.

LE FAIT (Produit-82, retour du 02/12/2026). Le porteur avait demandé que le consommé s affiche en
euros ; sur un écran dit « jugé », il restait en tokens. Proposition du produit : « La demande
devient un invariant d écran joué sur les pages servies de la recette : aucune cellule de
consommé ou de budget ne s écrit en tokens. »

Ce que ces cas vérifient, contre un vrai navigateur et une vraie instance servie, avec le fichier
d invariants que le produit déclare (`forge/invariants-affichage.json`) :

- FIXTURE ROUGE — une cellule « consommé » affiche « 1 315 tokens » sous un invariant qui interdit
  `tokens` : la violation est nommée (écran, sélecteur, texte trouvé), le pan échoue ;
- FIXTURE VERTE — la même cellule, en euros : l invariant est tenu, le pan passe ;
- sans fichier d invariants, le pan le dit en SKIP avec son motif, jamais vert ;
- un invariant mal formé est refusé et nommé ; un invariant qui ne se joue pas (sélecteur qui ne
  désigne rien) est un constat, pas un silence ; un motif `attendu` absent est une violation.
"""

from __future__ import annotations

import contextlib
import functools
import http.server
import json
import socketserver
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from forge_tests import authentification, classes
from forge_tests.adaptateurs import PANS_ATTENDUS, REGISTRE, affichage
from forge_tests.livrables import surface


def _page(consomme: str, budget: str) -> str:
    return f"""<!doctype html>
<html lang="fr">
<head><meta charset="utf-8"><title>Consommation</title></head>
<body>
  <h1>Consommation de l organisation</h1>
  <table id="consommation">
    <thead><tr><th>Organisation</th><th>Consommé</th><th>Budget</th></tr></thead>
    <tbody>
      <tr><td>Organisation A</td><td data-colonne="consomme">{consomme}</td>
          <td data-colonne="budget">{budget}</td></tr>
    </tbody>
  </table>
</body>
</html>
"""


class _ServeurMuet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_args: object) -> None:  # noqa: D102
        return


@contextlib.contextmanager
def _servir(dossier: Path) -> Iterator[str]:
    fabrique = functools.partial(_ServeurMuet, directory=str(dossier))
    serveur = socketserver.ThreadingTCPServer(("127.0.0.1", 0), fabrique)
    serveur.daemon_threads = True
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{serveur.server_address[1]}"
    finally:
        serveur.shutdown()
        serveur.server_close()


def _instance(tmp_path_factory: pytest.TempPathFactory, nom: str, page: str) -> Iterator[str]:
    racine = tmp_path_factory.mktemp(nom)
    (racine / "consommation.html").write_text(page, encoding="utf-8")
    with _servir(racine) as url:
        yield url


@pytest.fixture(scope="module")
def instance_rouge(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    yield from _instance(tmp_path_factory, "instance-tokens", _page("1 315 tokens", "40,00 €"))


@pytest.fixture(scope="module")
def instance_verte(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    yield from _instance(tmp_path_factory, "instance-euros", _page("12,40 €", "40,00 €"))


_VARIABLES = (
    "FORGE_TESTS_BASE_URL", "FORGE_TESTS_QUALIF_URL", "FORGE_TESTS_INVARIANTS_AFFICHAGE",
    "FORGE_TESTS_QUALIF_LOGIN", "FORGE_TESTS_QUALIF_PASSWORD", "FORGE_TESTS_LOGIN",
    "FORGE_TESTS_PASSWORD", "FORGE_TESTS_QUALIF_STORAGE_STATE",
    "FORGE_TESTS_QUALIF_STORAGE_STATES", "FORGE_TESTS_QUALIF_BEARER",
)


@pytest.fixture(autouse=True)
def _environnement_propre(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for cle in _VARIABLES:
        monkeypatch.delenv(cle, raising=False)
    monkeypatch.setattr(authentification, "ENV_DEPOT", tmp_path / "depot-absent" / ".env")


CONSOMME_EN_EUROS = {
    "id": "consomme-en-euros",
    "selecteur": "td[data-colonne=consomme]",
    "interdit": "tokens",
    "source": "demande du porteur de Produit-82, 02/12/2026",
}


def _projet(tmp_path: Path, invariants: list[dict] | None, ecrans: list[str] | None = None) -> Path:
    projet = tmp_path / "projet"
    (projet / "forge").mkdir(parents=True)
    if invariants is not None:
        (projet / affichage.FICHIER).write_text(
            json.dumps({"ecrans": ecrans or ["/consommation.html"], "invariants": invariants}),
            encoding="utf-8",
        )
    return projet


def _analyser(monkeypatch: pytest.MonkeyPatch, projet: Path, instance: str):  # noqa: ANN202
    monkeypatch.setenv("FORGE_TESTS_QUALIF_URL", instance)
    return affichage.analyser(projet)


IDENT = "invariant:/consommation.html|consomme-en-euros"


# --- La paire exigée ----------------------------------------------------------------------------


def test_FIXTURE_ROUGE_un_consomme_en_tokens_viole_l_invariant_et_la_violation_est_nommee(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance_rouge: str
) -> None:
    sortie = _analyser(monkeypatch, _projet(tmp_path, [CONSOMME_EN_EUROS]), instance_rouge)

    assert sortie.verdict == "FAIL", sortie.non_juge
    violations = [f for f in sortie.findings if f.classe == classes.INVARIANT_AFFICHAGE_VIOLE]
    assert [f.id for f in violations] == [IDENT]
    message = violations[0].message
    for attendu in ("/consommation.html", "td[data-colonne=consomme]", "« 1 315 tokens »",
                    "interdit « tokens »"):
        assert attendu in message, message
    assert sortie.surface is not None
    (detail,) = sortie.surface["invariants"]
    assert detail["statut"] == "viole" and detail["textes_fautifs"] == ["1 315 tokens"]
    # Joué, donc exercé ; violé, donc un constat : les deux se disent.
    assert IDENT in sortie.surface["elements_exerces"]


def test_FIXTURE_VERTE_la_meme_cellule_en_euros_tient_l_invariant(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance_verte: str
) -> None:
    sortie = _analyser(monkeypatch, _projet(tmp_path, [CONSOMME_EN_EUROS]), instance_verte)

    assert sortie.verdict == "PASS", [f.message for f in sortie.findings]
    assert sortie.findings == []
    (detail,) = sortie.surface["invariants"]
    assert detail["statut"] == "tenu" and detail["textes_fautifs"] == []
    assert detail["elements_lus"] == 1


# --- Sans fichier : SKIP motivé, jamais vert -----------------------------------------------------


def test_sans_fichier_d_invariants_le_pan_le_dit_en_SKIP_jamais_vert(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance_verte: str
) -> None:
    sortie = _analyser(monkeypatch, _projet(tmp_path, None), instance_verte)

    assert sortie.verdict == "SKIP"
    assert affichage.FICHIER in sortie.non_juge[-1]
    assert "jamais vert" in sortie.non_juge[-1]


def test_un_fichier_designe_et_introuvable_est_un_refus_pas_un_silence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance_verte: str
) -> None:
    monkeypatch.setenv(affichage.VARIABLE, "forge/ailleurs.json")
    sortie = _analyser(monkeypatch, _projet(tmp_path, [CONSOMME_EN_EUROS]), instance_verte)

    assert sortie.verdict == "SKIP"
    assert "ailleurs.json" in sortie.non_juge[-1] and "refus" in sortie.non_juge[-1]


def test_sans_instance_servie_le_pan_le_dit_en_SKIP(tmp_path: Path) -> None:
    sortie = affichage.analyser(_projet(tmp_path, [CONSOMME_EN_EUROS]))

    assert sortie.verdict == "SKIP"
    assert "aucune instance servie" in sortie.non_juge[-1]


# --- Déclarer n est pas jouer --------------------------------------------------------------------


def test_un_invariant_mal_forme_est_refuse_nomme_et_fait_echouer_le_pan(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance_verte: str
) -> None:
    mal_forme = {"id": "budget-en-euros", "selecteur": "td[data-colonne=budget]",
                 "interdit": "(tokens"}
    sortie = _analyser(
        monkeypatch, _projet(tmp_path, [CONSOMME_EN_EUROS, mal_forme]), instance_verte
    )

    assert sortie.verdict == "FAIL"
    refuse = next(f for f in sortie.findings if f.id == "invariant:refuse|budget-en-euros")
    assert "REFUSÉ" in refuse.message and "expression régulière" in refuse.message
    assert any("budget-en-euros" in n and "REFUSÉ" in n for n in sortie.non_juge)


def test_un_invariant_que_le_selecteur_ne_joue_pas_est_un_constat_pas_un_silence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance_verte: str
) -> None:
    absent = {"id": "cellule-absente", "selecteur": "td[data-colonne=inexistante]",
              "interdit": "tokens"}
    sortie = _analyser(monkeypatch, _projet(tmp_path, [absent]), instance_verte)

    assert sortie.verdict == "FAIL"
    constat = next(f for f in sortie.findings if f.id.endswith("|cellule-absente"))
    assert "jamais joué" in constat.message
    assert "ne désigne aucun élément" in constat.message


def test_un_motif_attendu_absent_est_une_violation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance_rouge: str, instance_verte: str
) -> None:
    en_euros = {"id": "consomme-attendu-en-euros", "selecteur": "td[data-colonne=consomme]",
                "attendu": "€"}
    rouge = _analyser(monkeypatch, _projet(tmp_path / "r", [en_euros]), instance_rouge)
    vert = _analyser(monkeypatch, _projet(tmp_path / "v", [en_euros]), instance_verte)

    assert rouge.verdict == "FAIL" and vert.verdict == "PASS"
    assert "attendu « € »" in rouge.findings[-1].message


# --- Le pan est appelable, et son chapitre se dérive ----------------------------------------------


def test_le_pan_est_declare_appelable_et_son_chapitre_range_par_ecran() -> None:
    assert "invariants-affichage" in PANS_ATTENDUS
    assert REGISTRE["invariants-affichage"].PAN == "invariants-affichage"
    chapitre = next(c for c in surface.chapitres(REGISTRE) if c["code"] == "F9")
    assert chapitre["pans"] == ["invariants-affichage"] and chapitre["decoupe"] == "ecran"
    assert surface.sous_chapitre("ecran", IDENT) == ("écran /consommation.html", True)

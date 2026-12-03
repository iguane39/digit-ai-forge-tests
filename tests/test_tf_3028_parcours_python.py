"""TF-3028 — le pan `controles` lit un parcours Playwright joué en Python, sans que le produit
modifie ses scripts.

LE FAIT (Produit-82, 02/12/2026). Joué sur deux copies servies de ce produit, le pan `controles`
(TF-3015) a rendu SKIP « aucun parcours mesuré — dépendances front non installées ». Les parcours du
produit sont des scripts Python AUTONOMES (`from playwright.sync_api import sync_playwright`, puis
`nav.new_context(...)`, lancés par `python <script> --portail <url>`), pas des tests pytest ni une
suite JavaScript, et aucun n écrit de trace.

Ce que ces cas vérifient, contre un vrai navigateur, une page servie par le test et le parcours
Python autonome ci-dessous, joué comme le produit le joue (un sous-processus, une commande) :

- FIXTURE ROUGE — le parcours clique le tri et ne saisit jamais la recherche : le pan, qui joue la
  commande déclarée par `FORGE_TESTS_PARCOURS_PYTHON`, nomme le champ, l écran n est pas jugé ;
- FIXTURE VERTE — le même parcours, avec la saisie : l écran est jugé ;
- RÉGRESSION — SANS le lanceur, le même parcours (saisie comprise) ne laisse aucune trace et le pan
  ne voit aucun geste ; un interpréteur qui ignore `PYTHONPATH` produit le même silence, et le pan
  le dit en nommant la variable ;
- la voie manuelle (le parcours écrit lui-même sa trace) et sa coexistence avec le lanceur ;
- un parcours en échec garde les gestes joués avant l échec, et le rapport nomme l échec.
"""

from __future__ import annotations

import contextlib
import functools
import http.server
import os
import socketserver
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from forge_tests import authentification, parcours_python
from forge_tests.adaptateurs import controles

_LIGNES = "\n".join(
    f"<tr><td>Membre {n:02d}</td><td>Équipe {'ABC'[n % 3]}</td></tr>" for n in range(1, 13)
)
_MEMBRES = f"""<!doctype html>
<html lang="fr">
<head><meta charset="utf-8"><title>Membres</title></head>
<body>
  <h1>Membres de l organisation</h1>
  <input type="search" id="recherche" placeholder="Rechercher un membre">
  <button type="button" data-fonctionnalite="trier-membres">Trier par nom</button>
  <table id="membres">
    <thead><tr><th>Nom</th><th>Équipe</th></tr></thead>
    <tbody>
{_LIGNES}
    </tbody>
  </table>
  <script>
    document.getElementById('recherche').addEventListener('input', (e) => {{
      const v = e.target.value.toLowerCase();
      for (const tr of document.querySelectorAll('#membres tbody tr')) {{
        tr.hidden = !tr.textContent.toLowerCase().includes(v);
      }}
    }});
  </script>
</body>
</html>
"""

#: Un parcours AUTONOME, tel que le produit en écrit : sync_playwright, aucun pytest, aucune trace.
_PARCOURS = '''"""Parcours autonome : python parcours.py --portail <url> [--saisie] [--echec]."""
import argparse
import sys

from playwright.sync_api import sync_playwright

analyseur = argparse.ArgumentParser()
analyseur.add_argument("--portail", required=True)
analyseur.add_argument("--saisie", action="store_true")
analyseur.add_argument("--echec", action="store_true")
analyseur.add_argument("--trace-propre")
options = analyseur.parse_args()

with sync_playwright() as pw:
    nav = pw.chromium.launch()
    ctx = nav.new_context(locale="fr-FR")
    if options.trace_propre:
        ctx.tracing.start(snapshots=True, screenshots=False)
    page = ctx.new_page()
    page.goto(options.portail + "/membres.html", wait_until="networkidle")
    page.get_by_role("button", name="Trier par nom").click()
    if options.saisie:
        page.get_by_role("searchbox").fill("Membre 1")
    if options.echec:
        raise AssertionError("le parcours échoue avant la fin")
    if options.trace_propre:
        ctx.tracing.stop(path=options.trace_propre)
    ctx.close()
    nav.close()
print("parcours terminé", file=sys.stdout)
'''

_VARIABLES = (
    "FORGE_TESTS_BASE_URL", "FORGE_TESTS_QUALIF_URL", "FORGE_TESTS_PARCOURS_TRACES",
    "FORGE_TESTS_PARCOURS_PYTHON", "FORGE_TESTS_QUALIF_ROUTES", "FORGE_TESTS_QUALIF_LOGIN",
    "FORGE_TESTS_QUALIF_PASSWORD", "FORGE_TESTS_LOGIN", "FORGE_TESTS_PASSWORD",
    "FORGE_TESTS_QUALIF_STORAGE_STATE", "FORGE_TESTS_QUALIF_STORAGE_STATES",
    "FORGE_TESTS_QUALIF_BEARER", "FORGE_TESTS_API_URL", "FORGE_TESTS_DELAI_FRONT_S",
    "FORGE_TESTS_TRACE_DOSSIER", "PYTHONPATH",
)

RECHERCHE = "controle:/membres.html|recherche:#recherche"
TRI = "controle:/membres.html|fonctionnalite:trier-membres"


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


@pytest.fixture(scope="module")
def instance(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    racine = tmp_path_factory.mktemp("instance-parcours-python")
    (racine / "membres.html").write_text(_MEMBRES, encoding="utf-8")
    with _servir(racine) as url:
        yield url


@pytest.fixture(scope="module")
def script(tmp_path_factory: pytest.TempPathFactory) -> Path:
    chemin = tmp_path_factory.mktemp("parcours-python") / "parcours.py"
    chemin.write_text(_PARCOURS, encoding="utf-8")
    return chemin


@pytest.fixture(autouse=True)
def _environnement_propre(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for cle in _VARIABLES:
        monkeypatch.delenv(cle, raising=False)
    monkeypatch.setattr(authentification, "ENV_DEPOT", tmp_path / "depot-absent" / ".env")


def _commande(
    script: Path, instance: str, *options: str, interpreteur: tuple[str, ...] = ()
) -> str:
    """La commande telle qu un produit la déclare : un interpréteur, un script, ses paramètres."""
    return " ".join(
        [f'"{sys.executable}"', *interpreteur, f'"{script}"', "--portail", instance, *options]
    )


def _analyser(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, commande: str
) -> controles.SortieAdaptateur:
    projet = tmp_path / "projet"
    projet.mkdir()
    monkeypatch.setenv("FORGE_TESTS_QUALIF_URL", instance)
    monkeypatch.setenv(parcours_python.VARIABLE, commande)
    return controles.analyser(projet)


def _ecran(sortie: controles.SortieAdaptateur, nom: str) -> dict:
    assert sortie.surface is not None, sortie.non_juge
    return next(e for e in sortie.surface["ecrans"] if e["ecran"] == nom)


# --- La paire exigée ----------------------------------------------------------------------------


def test_FIXTURE_ROUGE_le_parcours_python_sans_saisie_laisse_la_recherche_nommee(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, script: Path
) -> None:
    """Le parcours clique le tri, ne saisit jamais la recherche : le pan le joue sous trace."""
    sortie = _analyser(monkeypatch, tmp_path, instance, _commande(script, instance))

    assert sortie.verdict == "FAIL", sortie.non_juge
    constats = {f.id: f for f in sortie.findings}
    assert RECHERCHE in constats, sorted(constats)
    message = constats[RECHERCHE].message
    assert "#recherche" in message and "Rechercher un membre" in message, message
    assert "n est pas jugé" in message, message
    ecran = _ecran(sortie, "/membres.html")
    assert ecran["statut"] == "non_juge"
    assert [c["cle"] for c in ecran["non_actionnes"]] == ["recherche:#recherche"]
    assert sortie.surface["ecrans_non_juges"] == ["/membres.html"]
    # Le geste joué est bien MESURÉ : le tri, cliqué par le parcours, n est pas accusé.
    assert TRI in sortie.surface["elements_exerces"] and TRI not in constats
    assert parcours_python.VARIABLE in sortie.surface["parcours"]["provenance"]


def test_FIXTURE_VERTE_le_meme_parcours_python_avec_la_saisie_juge_l_ecran(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, script: Path
) -> None:
    sortie = _analyser(monkeypatch, tmp_path, instance, _commande(script, instance, "--saisie"))

    assert sortie.verdict == "PASS", [f.message for f in sortie.findings] + sortie.non_juge
    assert sortie.findings == []
    ecran = _ecran(sortie, "/membres.html")
    assert ecran["statut"] == "juge" and ecran["non_actionnes"] == []
    assert RECHERCHE in sortie.surface["elements_exerces"]
    assert sortie.surface["ecrans_juges"] == ["/membres.html"]
    assert sortie.surface["parcours"]["par_geste"] == {"clic": 1, "saisie": 1}


# --- La régression : sans le lanceur, le pan ne voit aucun geste --------------------------------


def test_REGRESSION_sans_le_lanceur_le_meme_parcours_ne_laisse_aucun_geste_au_pan(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, script: Path
) -> None:
    """Le parcours SAISIT la recherche, mais joué hors du lanceur il n écrit aucune trace."""
    traces = tmp_path / "traces-attendues"
    traces.mkdir()
    base = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    base[parcours_python.VARIABLE_DOSSIER] = str(traces)
    argv = [sys.executable, str(script), "--portail", instance, "--saisie"]
    sans = subprocess.run(  # noqa: S603 — le script de la fixture, joué par l interpréteur du test
        argv, capture_output=True, text=True, timeout=120, env=base, check=False,
    )
    assert sans.returncode == 0, sans.stderr
    assert list(traces.rglob("*.zip")) == [], "aucune archive ne doit exister sans injection"
    # Témoin : le MÊME processus, avec le seul dossier d injection en tête de PYTHONPATH.
    avec = subprocess.run(  # noqa: S603
        argv, capture_output=True, text=True, timeout=120, check=False,
        env={**base, "PYTHONPATH": str(parcours_python.INJECTION)},
    )
    assert avec.returncode == 0, avec.stderr
    assert len(list(traces.rglob("*.zip"))) == 1, "avec l injection, la trace existe"
    for archive in traces.rglob("*.zip"):
        archive.unlink()

    projet = tmp_path / "projet"
    projet.mkdir()
    monkeypatch.setenv("FORGE_TESTS_QUALIF_URL", instance)
    monkeypatch.setenv("FORGE_TESTS_PARCOURS_TRACES", str(traces))
    sortie = controles.analyser(projet)

    assert sortie.verdict == "SKIP", sortie.non_juge
    assert sortie.surface is None and sortie.findings == []
    assert "aucune archive de trace lisible" in sortie.non_juge[-1]


def test_REGRESSION_un_interpreteur_qui_ignore_pythonpath_est_dit_sans_trace_avec_la_variable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, script: Path
) -> None:
    """`python -I` ignore PYTHONPATH : pas d injection, et le pan le DIT au lieu de se taire."""
    commande = _commande(script, instance, "--saisie", interpreteur=("-I",))
    sortie = _analyser(monkeypatch, tmp_path, instance, commande)

    assert sortie.verdict == "SKIP", sortie.non_juge
    motif = sortie.non_juge[-1]
    assert "n a écrit aucune trace" in motif and parcours_python.VARIABLE in motif, motif
    assert "FORGE_TESTS_PARCOURS_TRACES" in motif, motif  # la voie manuelle est nommée


def test_le_skip_sans_aucun_parcours_nomme_la_variable_a_declarer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str
) -> None:
    projet = tmp_path / "projet"
    projet.mkdir()
    monkeypatch.setenv("FORGE_TESTS_QUALIF_URL", instance)
    sortie = controles.analyser(projet)

    assert sortie.verdict == "SKIP"
    motif = sortie.non_juge[-1]
    assert "aucun parcours mesuré" in motif, motif
    assert parcours_python.VARIABLE in motif and "FORGE_TESTS_PARCOURS_TRACES" in motif, motif
    assert "sync_playwright" in motif, motif


# --- La voie manuelle, et sa coexistence avec le lanceur ----------------------------------------


def test_voie_manuelle_le_parcours_qui_ecrit_sa_propre_trace_est_lu_sans_lanceur(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, script: Path
) -> None:
    propre = tmp_path / "ma-trace.zip"
    sans_injection = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    joue = subprocess.run(  # noqa: S603
        [sys.executable, str(script), "--portail", instance, "--saisie",
         "--trace-propre", str(propre)],
        capture_output=True, text=True, timeout=120, env=sans_injection, check=False,
    )
    assert joue.returncode == 0 and propre.is_file(), joue.stderr

    projet = tmp_path / "projet"
    projet.mkdir()
    monkeypatch.setenv("FORGE_TESTS_QUALIF_URL", instance)
    monkeypatch.setenv("FORGE_TESTS_PARCOURS_TRACES", str(propre))
    sortie = controles.analyser(projet)

    assert sortie.verdict == "PASS", [f.message for f in sortie.findings] + sortie.non_juge
    assert sortie.surface["parcours"]["par_geste"] == {"clic": 1, "saisie": 1}


def test_un_parcours_qui_pilote_sa_propre_trace_n_est_pas_casse_par_le_lanceur(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, script: Path
) -> None:
    """Son `tracing.start` est sans effet ; son `stop(path=...)` écrit son fichier et le nôtre."""
    propre = tmp_path / "ma-trace.zip"
    commande = _commande(script, instance, "--saisie", "--trace-propre", f'"{propre}"')
    sortie = _analyser(monkeypatch, tmp_path, instance, commande)

    assert sortie.verdict == "PASS", [f.message for f in sortie.findings] + sortie.non_juge
    assert propre.is_file(), "le produit garde la trace qu il a demandée"
    assert sortie.surface["parcours"]["par_geste"] == {"clic": 1, "saisie": 1}


# --- Un parcours en échec, une commande qui ne démarre pas --------------------------------------


def test_un_parcours_en_echec_garde_les_gestes_joues_et_nomme_son_echec(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, script: Path
) -> None:
    sortie = _analyser(
        monkeypatch, tmp_path, instance, _commande(script, instance, "--saisie", "--echec")
    )

    assert sortie.verdict == "PASS", [f.message for f in sortie.findings] + sortie.non_juge
    assert sortie.surface["parcours"]["par_geste"] == {"clic": 1, "saisie": 1}
    echec = [n for n in sortie.non_juge if "s est terminé en échec" in n]
    assert echec and "code 1" in echec[0] and "AssertionError" in echec[0], sortie.non_juge
    rapport = " ".join(sortie.non_juge)
    assert "le parcours échoue" not in rapport, "le message d erreur n est pas cité"


def test_une_commande_introuvable_est_dite_sans_deviner(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str
) -> None:
    sortie = _analyser(monkeypatch, tmp_path, instance, "interpreteur-qui-n-existe-pas x.py")

    assert sortie.verdict == "SKIP", sortie.non_juge
    assert "parcours Python non abouti" in sortie.non_juge[-1], sortie.non_juge[-1]
    assert "lancement impossible" in sortie.non_juge[-1], sortie.non_juge[-1]


def test_la_commande_se_declare_dans_le_contrat_du_projet(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, script: Path
) -> None:
    """`<projet>/.env.forge-tests` porte la commande : le contrat voyage avec le produit."""
    projet = tmp_path / "projet"
    projet.mkdir()
    commande = _commande(script, instance, "--saisie")
    # Le lecteur du fichier ôte les guillemets qui entourent une valeur : une commande qui commence
    # par un chemin entre guillemets se déclare donc entre guillemets SIMPLES.
    (projet / ".env.forge-tests").write_text(
        f"{parcours_python.VARIABLE}='{commande}'\n", encoding="utf-8"
    )
    monkeypatch.setenv("FORGE_TESTS_QUALIF_URL", instance)
    try:
        sortie = controles.analyser(projet)
    finally:
        os.environ.pop(parcours_python.VARIABLE, None)  # `charger_env` pose, il ne rend pas

    assert sortie.verdict == "PASS", [f.message for f in sortie.findings] + sortie.non_juge


def test_la_commande_se_decoupe_sans_interpreteur_de_commandes() -> None:
    if os.name == "nt":
        mots = parcours_python.decouper(
            '"C:\\Program Files\\Python312\\python.exe" tests\\e2e.py --portail http://h:1'
        )
        assert mots[0] == "C:\\Program Files\\Python312\\python.exe"
    else:
        mots = parcours_python.decouper(
            '"/opt/python 3/bin/python" tests/e2e.py --portail http://h:1'
        )
        assert mots[0] == "/opt/python 3/bin/python"
    assert mots[1:] == [mots[1], "--portail", "http://h:1"] and mots[1].endswith("e2e.py")

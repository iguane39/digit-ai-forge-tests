"""TF-3015 — un écran ne se dit « jugé » que si chacun de ses contrôles a été actionné.

LE FAIT (Produit-82, retour du 02/12/2026). 56 écrans avaient été dits « jugés » par des oracles
de rendu, alors qu aucun test n avait actionné leurs contrôles. Le lendemain, le porteur trouvait
3 défauts sur l un d eux : la recherche d une table ne filtrait pas (45 lignes sur 45 après
saisie), le rôle ne se changeait pas depuis la ligne, le consommé restait en tokens. Le seul test
du champ de recherche vérifiait qu un nom piégé restait du texte.

Proposition du produit, mot pour mot : « forge-tests relève chaque `data-fonctionnalite` et chaque
champ de recherche des écrans servis, puis rend la liste de ceux qu aucune étape de parcours
n exerce. Un écran ne se dit « jugé » que si cette liste est vide. »

Ce que ces cas vérifient, contre un vrai navigateur, une vraie instance servie et une vraie trace
Playwright (le parcours de la fixture est joué sous `tracing`, comme `--trace on` le fait pour la
suite e2e d un produit) :

- FIXTURE ROUGE — l écran porte une table de 45 lignes et un champ de recherche ; le parcours
  clique le tri et ne saisit jamais la recherche : le relevé nomme le champ (sélecteur, libellé),
  l écran n est pas jugé, le pan échoue ;
- FIXTURE VERTE — le même écran, le même parcours plus une étape qui saisit une valeur dans la
  recherche : la liste est vide pour ce contrôle, l écran est jugé ;
- un contrôle de ligne se compte par famille (45 listes de rôle = un contrôle) ; un geste sur la
  ligne 7 la rend actionnée, les familles voisines restent nommées ;
- TF-3017 (part de parcours) : la cible statique de chaque contrôle de ligne (méthode, adresse,
  valeur) est exposée au rapport, ligne par ligne, sans jugement.
"""

from __future__ import annotations

import contextlib
import functools
import http.server
import json
import socketserver
import threading
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from forge_tests import authentification, execution, trace_parcours
from forge_tests.adaptateurs import PANS_ATTENDUS, REGISTRE, controles
from forge_tests.livrables import surface

_LIGNES = "\n".join(
    f"<tr><td>Membre {n:02d}</td><td>Équipe {'ABC'[n % 3]}</td></tr>" for n in range(1, 46)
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
    document.querySelector('[data-fonctionnalite=trier-membres]').addEventListener('click', () => {{
      const corps = document.querySelector('#membres tbody');
      [...corps.rows].reverse().forEach((tr) => corps.appendChild(tr));
    }});
  </script>
</body>
</html>
"""

_RANGEES_ROLES = "\n".join(
    f'<tr><td>Membre {n:02d}</td>'
    f'<td><form method="post" action="/membres/{n}/role">'
    f'<select name="role"><option>lecteur</option><option>admin</option></select>'
    f'<button type="submit">Changer</button></form></td>'
    f'<td><a href="/membres/{n}">Fiche</a></td></tr>'
    for n in range(1, 46)
)
_ROLES = f"""<!doctype html>
<html lang="fr">
<head><meta charset="utf-8"><title>Rôles</title></head>
<body>
  <h1>Rôles des membres</h1>
  <table id="equipe">
    <thead><tr><th>Nom</th><th>Rôle</th><th>Détail</th></tr></thead>
    <tbody>
{_RANGEES_ROLES}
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
    """Une instance SERVIE, comme la recette en sert une aux pans qui jugent le rendu."""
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
    racine = tmp_path_factory.mktemp("instance-controles")
    (racine / "membres.html").write_text(_MEMBRES, encoding="utf-8")
    (racine / "roles.html").write_text(_ROLES, encoding="utf-8")
    with _servir(racine) as url:
        yield url


Etape = Callable[[object], None]


def _jouer_parcours(url: str, etapes: list[Etape], archive: Path) -> Path:
    """Le parcours de la fixture, joué sous trace Playwright (instantanés compris)."""
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pilote:
        navigateur = pilote.chromium.launch()
        contexte = navigateur.new_context()
        contexte.tracing.start(snapshots=True, screenshots=False)
        page = contexte.new_page()
        page.goto(url, wait_until="networkidle")
        for etape in etapes:
            etape(page)
        contexte.tracing.stop(path=str(archive))
        navigateur.close()
    return archive


def _trier(page) -> None:  # noqa: ANN001
    page.get_by_role("button", name="Trier par nom").click()


def _rechercher(page) -> None:  # noqa: ANN001
    page.get_by_role("searchbox").fill("Membre 1")


def _changer_role_ligne_7(page) -> None:  # noqa: ANN001
    page.get_by_role("row", name="Membre 07").get_by_role("combobox").select_option("admin")


@pytest.fixture(scope="module")
def traces(instance: str, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    dossier = tmp_path_factory.mktemp("traces-controles")
    membres = f"{instance}/membres.html"
    return {
        "rouge": _jouer_parcours(membres, [_trier], dossier / "rouge.zip"),
        "vert": _jouer_parcours(membres, [_trier, _rechercher], dossier / "vert.zip"),
        "roles": _jouer_parcours(
            f"{instance}/roles.html", [_changer_role_ligne_7], dossier / "roles.zip"
        ),
    }


_VARIABLES = (
    "FORGE_TESTS_BASE_URL", "FORGE_TESTS_QUALIF_URL", "FORGE_TESTS_PARCOURS_TRACES",
    "FORGE_TESTS_QUALIF_ROUTES", "FORGE_TESTS_QUALIF_LOGIN", "FORGE_TESTS_QUALIF_PASSWORD",
    "FORGE_TESTS_LOGIN", "FORGE_TESTS_PASSWORD", "FORGE_TESTS_QUALIF_STORAGE_STATE",
    "FORGE_TESTS_QUALIF_STORAGE_STATES", "FORGE_TESTS_QUALIF_BEARER", "FORGE_TESTS_API_URL",
)


@pytest.fixture(autouse=True)
def _environnement_propre(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for cle in _VARIABLES:
        monkeypatch.delenv(cle, raising=False)
    monkeypatch.setattr(authentification, "ENV_DEPOT", tmp_path / "depot-absent" / ".env")


def _analyser(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, archive: Path
) -> controles.SortieAdaptateur:
    projet = tmp_path / "projet"
    projet.mkdir()
    monkeypatch.setenv("FORGE_TESTS_QUALIF_URL", instance)
    monkeypatch.setenv("FORGE_TESTS_PARCOURS_TRACES", str(archive))
    return controles.analyser(projet)


def _ecran(sortie: controles.SortieAdaptateur, nom: str) -> dict:
    assert sortie.surface is not None, sortie.non_juge
    return next(e for e in sortie.surface["ecrans"] if e["ecran"] == nom)


RECHERCHE = "controle:/membres.html|recherche:#recherche"
TRI = "controle:/membres.html|fonctionnalite:trier-membres"


# --- La paire exigée ----------------------------------------------------------------------------


def test_FIXTURE_ROUGE_la_recherche_jamais_saisie_est_nommee_et_l_ecran_n_est_pas_juge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, traces: dict[str, Path]
) -> None:
    """Table de 45 lignes, champ de recherche, parcours qui ne le saisit jamais."""
    sortie = _analyser(monkeypatch, tmp_path, instance, traces["rouge"])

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
    assert TRI in sortie.surface["elements_exerces"]
    assert TRI not in constats


def test_FIXTURE_VERTE_une_etape_qui_saisit_la_recherche_vide_la_liste(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, traces: dict[str, Path]
) -> None:
    """Le même écran ; le parcours saisit une valeur dans la recherche."""
    sortie = _analyser(monkeypatch, tmp_path, instance, traces["vert"])

    assert sortie.verdict == "PASS", [f.message for f in sortie.findings]
    assert sortie.findings == []
    ecran = _ecran(sortie, "/membres.html")
    assert ecran["statut"] == "juge"
    assert ecran["non_actionnes"] == []
    assert RECHERCHE in sortie.surface["elements_exerces"]
    assert sortie.surface["ecrans_juges"] == ["/membres.html"]
    assert sortie.surface["parcours"]["par_geste"] == {"clic": 1, "saisie": 1}


# --- Lignes, familles, et la cible exposée (TF-3017) ---------------------------------------------


def test_un_controle_de_ligne_se_compte_par_famille_et_un_geste_sur_une_ligne_la_couvre(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, traces: dict[str, Path]
) -> None:
    sortie = _analyser(monkeypatch, tmp_path, instance, traces["roles"])

    ecran = _ecran(sortie, "/roles.html")
    familles = {c["cle"]: c for c in ecran["controles"]}
    assert set(familles) == {
        "ligne:#equipe:c1:select#0", "ligne:#equipe:c1:button#0", "ligne:#equipe:c2:a#0",
    }, sorted(familles)
    assert all(c["occurrences"] == 45 for c in familles.values())
    assert familles["ligne:#equipe:c1:select#0"]["actionne"] is True
    assert ecran["statut"] == "non_juge"
    manquants = {c["cle"] for c in ecran["non_actionnes"]}
    assert manquants == {"ligne:#equipe:c1:button#0", "ligne:#equipe:c2:a#0"}
    message = next(
        f.message for f in sortie.findings if f.id.endswith("|ligne:#equipe:c2:a#0")
    )
    assert "45 occurrences, aucune actionnée" in message and "Fiche" in message, message


def test_TF_3017_la_cible_statique_de_chaque_controle_de_ligne_est_exposee_sans_jugement(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str, traces: dict[str, Path]
) -> None:
    sortie = _analyser(monkeypatch, tmp_path, instance, traces["roles"])

    familles = {c["cle"]: c for c in _ecran(sortie, "/roles.html")["controles"]}
    liste, bouton, lien = (
        familles["ligne:#equipe:c1:select#0"],
        familles["ligne:#equipe:c1:button#0"],
        familles["ligne:#equipe:c2:a#0"],
    )
    assert liste["cibles_total"] == bouton["cibles_total"] == lien["cibles_total"] == 45
    assert len(liste["cibles"]) == controles.PLAFOND_CIBLES
    premiere = liste["cibles"][0]
    assert premiere["rang"] == 0 and premiere["ligne"] == "Membre 01"
    assert premiere["methode"] == "POST"
    assert premiere["adresse"].endswith("/membres/1/role")
    assert premiere["valeur"] == "role=lecteur"
    # Deux contrôles de la même ligne, la même cible : exposé, jamais jugé ici (forge-design).
    assert (bouton["cibles"][0]["methode"], bouton["cibles"][0]["adresse"]) == (
        "POST", premiere["adresse"]
    )
    assert lien["cibles"][6] == {
        "rang": 6, "ligne": "Membre 07", "methode": "GET",
        "adresse": f"{instance}/membres/7", "valeur": None,
    }
    assert not any("cible" in f.message for f in sortie.findings)


# --- La lecture de la trace : ce qu un geste a visé, jamais deviné -------------------------------


def _archive(tmp_path: Path, lignes: list[dict]) -> Path:
    chemin = tmp_path / "synthetique.zip"
    with zipfile.ZipFile(chemin, "w") as archive:
        archive.writestr("trace.trace", "\n".join(json.dumps(x) for x in lignes) + "\n")
    return chemin


def test_la_trace_resout_les_references_et_ne_rattache_que_le_geste_marque(
    tmp_path: Path,
) -> None:
    """Le format mesuré sur Playwright 1.62 : `[[recul, rang]]` vise le rang-ième nœud, en ordre
    suffixe, de l instantané `recul` fois plus tôt dans le même cadre."""
    url = "http://exemple.test/membres"
    avant = ["HTML", {}, ["BODY", {}, ["INPUT", {"id": "q"}], ["P", {}, "texte"]]]
    marque = [
        "HTML", {},
        ["BODY", {}, ["INPUT", {"id": "q", trace_parcours.CIBLE: ""}], [[1, 2]]],
    ]

    def instantane(nom: str, html: object) -> dict:
        return {"type": "frame-snapshot", "snapshot": {
            "callId": nom.split("@", 1)[1], "snapshotName": nom, "frameId": "cadre@1",
            "frameUrl": url, "isMainFrame": True, "html": html,
        }}

    chemin = _archive(tmp_path, [
        {"type": "before", "callId": "call@1", "method": "fill",
         "params": {"selector": "#q", "value": "x"}},
        instantane("before@call@1", avant),
        instantane("input@call@1", marque),
        {"type": "after", "callId": "call@1"},
        {"type": "before", "callId": "call@2", "method": "click", "params": {"selector": "#z"}},
        {"type": "after", "callId": "call@2", "error": {"message": "délai dépassé"}},
        {"type": "before", "callId": "call@3", "method": "click", "params": {"selector": "#y"}},
        {"type": "after", "callId": "call@3"},
        {"type": "before", "callId": "call@4", "method": "hover", "params": {"selector": "#q"}},
    ])

    parcours = trace_parcours.lire(chemin)

    assert parcours.illisible is None
    assert parcours.ecrans == [url]
    assert parcours.echoues == 1 and parcours.sans_instantane == 1
    assert [(g.methode, g.geste) for g in parcours.gestes] == [
        ("fill", "saisie"), ("click", "clic")
    ]
    assert parcours.gestes[0].document() == (
        '<!doctype html><html><body><input id="q" __playwright_target__="">'
        "<p>texte</p></body></html>"
    )
    assert parcours.gestes[1].document() is None


def test_une_archive_sans_trace_est_dite_illisible_jamais_vide_en_silence(tmp_path: Path) -> None:
    chemin = tmp_path / "vide.zip"
    with zipfile.ZipFile(chemin, "w") as archive:
        archive.writestr("lisez-moi.txt", "rien")
    assert trace_parcours.lire(chemin).illisible == "aucun fichier .trace dans l archive"
    assert trace_parcours.archives([tmp_path]) == []


def test_les_traces_de_la_suite_e2e_sont_conservees_hors_du_projet(tmp_path: Path) -> None:
    projet = tmp_path / "projet-conserve"
    archive = _archive(tmp_path, [{"type": "before", "callId": "c", "method": "click"}])
    assert execution.traces_du_parcours(projet) is None

    execution._TRACES_PARCOURS[str(projet)] = []
    try:
        execution._conserver_trace(projet, archive)
        conservees = execution.traces_du_parcours(projet)
        assert conservees is not None and len(conservees) == 1
        assert conservees[0].is_file() and not conservees[0].is_relative_to(projet)
        assert conservees[0].read_bytes() == archive.read_bytes()
    finally:
        execution._TRACES_PARCOURS.pop(str(projet), None)


# --- Sans instance, sans parcours : SKIP motivé, jamais vert --------------------------------------


def test_sans_instance_servie_le_pan_le_dit_en_SKIP(tmp_path: Path) -> None:
    sortie = controles.analyser(tmp_path)
    assert sortie.verdict == "SKIP"
    assert "aucune instance servie" in sortie.non_juge[-1]
    assert "FORGE_TESTS_QUALIF_URL" in sortie.non_juge[-1]


def test_des_traces_declarees_introuvables_rendent_SKIP_avec_le_chemin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance: str
) -> None:
    vide = tmp_path / "aucune-trace"
    vide.mkdir()
    sortie = _analyser(monkeypatch, tmp_path, instance, vide)
    assert sortie.verdict == "SKIP"
    assert "aucune archive de trace lisible" in sortie.non_juge[-1]
    assert str(vide) in sortie.non_juge[-1]


# --- Le pan est appelable, et son chapitre se dérive ----------------------------------------------


def test_le_pan_est_declare_appelable_et_son_chapitre_range_par_ecran() -> None:
    assert "controles" in PANS_ATTENDUS
    assert REGISTRE["controles-parcours"].PAN == "controles"
    chapitre = next(c for c in surface.chapitres(REGISTRE) if c["code"] == "F8")
    assert chapitre["pans"] == ["controles"] and chapitre["decoupe"] == "ecran"
    assert surface.sous_chapitre("ecran", RECHERCHE) == ("écran /membres.html", True)

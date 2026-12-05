"""TF-3030 à TF-3037 — huit familles de gestes du front, chacune jouée en navigateur sur l instance
servie, avec sa paire rouge et verte.

LE FAIT (inventaire mesuré du 02/12/2026, étude « Familles de tests du front »). Le tri de colonnes,
la pagination, la double soumission, l aller-retour avec persistance, les droits par rôle actionnés,
l état de chargement, le lien profond et les formats régionaux n étaient exercés par AUCUN geste en
navigateur : un tri qui ne trie pas passait tous les pans.

Ce que ces cas vérifient, contre un vrai navigateur et une vraie instance servie :

- FIXTURES DES BANCS — les pages servies `qualif-web/` des deux bancs de la recette portent, pour
  sept familles, le défaut au banc rouge (tri qui ne trie pas, page suivante qui remontre les mêmes
  lignes, bouton qui laisse doubler l envoi, donnée perdue au rechargement, liste dite vide pendant
  le chargement, adresse non relue, montants restés en français après le passage en anglais) et le
  geste réussi au banc vert ; chaque famille se lit au rapport, exercée ou non ;
- DROITS PAR RÔLE (g) — sur une instance à deux sessions étiquetées et une matrice des droits : le
  lecteur à qui la suppression est interdite voit le lien et son clic aboutit (rouge), ou ne le voit
  pas (vert) ; sans écriture déclarée, le lien montré est un signalement, pas une action jouée ;
- SANS SURFACE, le pan sort `SKIP` motivé, jamais `PASS` ; sans écriture déclarée, la double
  soumission et l aller-retour ne sont pas joués, et le rapport le dit ;
- LECTURE DES PARCOURS DU PRODUIT — un parcours Python autonome qui trie la table est lu (TF-3028) :
  la famille du tri y compte un geste, la pagination aucun.
"""

from __future__ import annotations

import contextlib
import functools
import http.server
import json
import re
import shutil
import socketserver
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from forge_tests import authentification, classes, parcours_python
from forge_tests.adaptateurs import PANS_ATTENDUS, REGISTRE, gestes
from forge_tests.livrables import surface

RACINE = Path(__file__).resolve().parent.parent
BANCS = RACINE / "fixtures"

_VARIABLES = (
    "FORGE_TESTS_BASE_URL", "FORGE_TESTS_QUALIF_URL", "FORGE_TESTS_QUALIF_ROUTES",
    "FORGE_TESTS_QUALIF_LOGIN", "FORGE_TESTS_QUALIF_PASSWORD", "FORGE_TESTS_LOGIN",
    "FORGE_TESTS_PASSWORD", "FORGE_TESTS_QUALIF_STORAGE_STATE",
    "FORGE_TESTS_QUALIF_STORAGE_STATES", "FORGE_TESTS_QUALIF_BEARER",
    "FORGE_TESTS_PARCOURS_TRACES", "FORGE_TESTS_PARCOURS_PYTHON", gestes.VARIABLE_ECRITURE,
    gestes.VARIABLE_PLAFOND, "PYTHONPATH",
)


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


@pytest.fixture(autouse=True)
def _environnement_propre(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for cle in _VARIABLES:
        monkeypatch.delenv(cle, raising=False)
    monkeypatch.setattr(authentification, "ENV_DEPOT", tmp_path / "depot-absent" / ".env")


def _jouer_banc(nom: str, tmp_path_factory: pytest.TempPathFactory) -> gestes.SortieAdaptateur:
    """Le pan joué sur les pages servies d un banc, écriture déclarée, comme le fait la recette."""
    with pytest.MonkeyPatch.context() as mp:
        for cle in _VARIABLES:
            mp.delenv(cle, raising=False)
        mp.setattr(authentification, "ENV_DEPOT", tmp_path_factory.mktemp("env") / ".env")
        projet = tmp_path_factory.mktemp(f"projet-{nom}")
        with _servir(BANCS / nom / "qualif-web") as url:
            mp.setenv("FORGE_TESTS_QUALIF_URL", url)
            mp.setenv(gestes.VARIABLE_ECRITURE, "1")
            return gestes.analyser(projet)


@pytest.fixture(scope="module")
def banc_rouge(tmp_path_factory: pytest.TempPathFactory) -> gestes.SortieAdaptateur:
    return _jouer_banc("banc-rouge", tmp_path_factory)


@pytest.fixture(scope="module")
def banc_vert(tmp_path_factory: pytest.TempPathFactory) -> gestes.SortieAdaptateur:
    return _jouer_banc("banc-vert", tmp_path_factory)


#: Les sept familles que portent les bancs : (famille, classe du constat, écran du défaut planté).
FAMILLES_DU_BANC = [
    ("a3", classes.TRI_SANS_EFFET, "/tri.html"),
    ("a4", classes.PAGINATION_SANS_EFFET, "/pagination.html"),
    ("d2", classes.DOUBLE_SOUMISSION_ACCEPTEE, "/envoi.html"),
    ("e", classes.DONNEE_PERDUE_AU_RECHARGEMENT, "/envoi.html"),
    ("h3", classes.CHARGEMENT_SANS_ETAT, "/chargement.html"),
    ("h4", classes.ETAT_D_ADRESSE_NON_RELU, "/adresse.html"),
    ("i3", classes.FORMAT_CONTRAIRE_A_LA_LANGUE, "/formats.html"),
]


# --- Les paires rouge et verte, sur les bancs de la recette -------------------------------------


@pytest.mark.parametrize(("famille", "classe", "ecran"), FAMILLES_DU_BANC)
def test_FIXTURE_ROUGE_le_defaut_plante_est_nomme_par_la_classe_de_sa_famille(
    banc_rouge: gestes.SortieAdaptateur, famille: str, classe: str, ecran: str
) -> None:
    constats = [f for f in banc_rouge.findings if f.id.startswith(f"geste:{famille}:{ecran}|")]

    assert [f.classe for f in constats] and {f.classe for f in constats} == {classe}, [
        (f.id, f.classe, f.message) for f in banc_rouge.findings
    ]
    assert all(f.severite == "bloquant" for f in constats)
    lecture = banc_rouge.surface["familles"][famille]
    assert lecture["statut"] == "exercee" and lecture["verdict"] == "FAIL", lecture
    assert banc_rouge.verdict == "FAIL"


@pytest.mark.parametrize(("famille", "classe", "ecran"), FAMILLES_DU_BANC)
def test_FIXTURE_VERTE_le_meme_geste_reussit_et_la_famille_est_exercee(
    banc_vert: gestes.SortieAdaptateur, famille: str, classe: str, ecran: str
) -> None:
    assert not [f for f in banc_vert.findings if f.classe == classe], [
        (f.id, f.message) for f in banc_vert.findings
    ]
    lecture = banc_vert.surface["familles"][famille]
    assert lecture["statut"] == "exercee" and lecture["verdict"] == "PASS", lecture
    assert ecran in lecture["ecrans"], lecture


def test_le_banc_vert_sort_PASS_sans_aucun_constat_et_g_y_est_lu_non_exerce(
    banc_vert: gestes.SortieAdaptateur,
) -> None:
    assert banc_vert.verdict == "PASS", [(f.id, f.message) for f in banc_vert.findings]
    assert banc_vert.findings == []
    droits = banc_vert.surface["familles"]["g"]
    assert droits["statut"] == "non_exercee" and droits["verdict"] == "SKIP"
    assert "matrice-droits.json" in droits["motif"]
    assert any("famille g" in n and "NON EXERCÉE" in n for n in banc_vert.non_juge)


def test_les_messages_rouges_disent_ce_que_le_geste_a_vu(
    banc_rouge: gestes.SortieAdaptateur,
) -> None:
    messages = {f.classe: f.message for f in banc_rouge.findings}

    assert "tri qui ne trie pas" in messages[classes.TRI_SANS_EFFET]
    assert "mêmes" in messages[classes.PAGINATION_SANS_EFFET]
    assert "2 écritures" in messages[classes.DOUBLE_SOUMISSION_ACCEPTEE]
    assert "disparu une fois l écran rechargé" in messages[classes.DONNEE_PERDUE_AU_RECHARGEMENT]
    assert "Aucune commande enregistrée" in messages[classes.CHARGEMENT_SANS_ETAT]
    assert "statut=archivees" in messages[classes.ETAT_D_ADRESSE_NON_RELU]
    # Le constat cite le texte RENDU : Intl écrit « 1 315,40 € » avec des espaces insécables.
    assert "1 315,40 €" in re.sub(r"\s", " ", messages[classes.FORMAT_CONTRAIRE_A_LA_LANGUE])
    ecrit = banc_rouge.surface["familles"]["e"]["cas"][0]["ecrit"]
    assert any(ecrit in n for n in banc_rouge.non_juge), "la valeur écrite se nomme au rapport"


# --- Sans surface : SKIP motivé, jamais PASS ---------------------------------------------------


def test_sans_aucune_surface_le_pan_sort_SKIP_famille_par_famille(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(
        '<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>Accueil</title></head>'
        "<body><h1>Accueil</h1><p>Rien à trier ni à envoyer.</p></body></html>",
        encoding="utf-8",
    )
    with _servir(site) as url:
        monkeypatch.setenv("FORGE_TESTS_QUALIF_URL", url)
        monkeypatch.setenv(gestes.VARIABLE_ECRITURE, "1")
        sortie = gestes.analyser(tmp_path / "projet")

    assert sortie.verdict == "SKIP"
    assert "jamais vert" in sortie.non_juge[-1]
    familles = sortie.surface["familles"]
    assert set(familles) == set(gestes.FAMILLES)
    assert all(f["statut"] == "non_exercee" and f["verdict"] == "SKIP" for f in familles.values())
    assert "surface introuvable" in familles["a3"]["motif"]


def test_sans_instance_servie_le_pan_le_dit_en_SKIP(tmp_path: Path) -> None:
    sortie = gestes.analyser(tmp_path / "projet")

    assert sortie.verdict == "SKIP"
    assert "aucune instance servie" in sortie.non_juge[-1]


def test_sans_ecriture_declaree_double_soumission_et_aller_retour_ne_sont_pas_joues(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    site = tmp_path / "site"
    site.mkdir()
    shutil.copyfile(BANCS / "banc-rouge" / "qualif-web" / "envoi.html", site / "envoi.html")
    (site / "index.html").write_text(
        '<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>Accueil</title></head>'
        '<body><h1>Accueil</h1><a href="/envoi.html">Nouvelle commande</a></body></html>',
        encoding="utf-8",
    )
    with _servir(site) as url:
        monkeypatch.setenv("FORGE_TESTS_QUALIF_URL", url)
        sortie = gestes.analyser(tmp_path / "projet")

    familles = sortie.surface["familles"]
    for code in ("d2", "e"):
        assert familles[code]["statut"] == "non_exercee", familles[code]
        assert gestes.VARIABLE_ECRITURE in familles[code]["motif"]
    assert not [f for f in sortie.findings if f.classe == classes.DOUBLE_SOUMISSION_ACCEPTEE]
    assert sortie.verdict == "SKIP"


# --- Droits par rôle, vus et actionnés (g) -------------------------------------------------------

_PAGE_COMMANDES = """<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><title>Commandes</title></head>
<body>
  <h1>Commandes</h1>
  <ul><li>Commande 1 — Lasagnes
    <a id="supprimer-1" href="/supprimer.html?id=1">Supprimer</a></li></ul>
  <script>
    const role = localStorage.getItem('role');
    __GARDE__
  </script>
</body></html>
"""

_MATRICE = {
    "profils": ["admin", "lecteur"],
    "actions": [
        {"nom": "supprimer", "methode": "GET", "route": "/supprimer.html",
         "attendu": {"admin": 200, "lecteur": 403}},
    ],
}


def _instance_a_roles(tmp_path: Path, garde: str) -> Path:
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(_PAGE_COMMANDES.replace("__GARDE__", garde), encoding="utf-8")
    (site / "supprimer.html").write_text(
        '<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>Supprimée</title>'
        "</head><body><h1>Commande supprimée</h1></body></html>",
        encoding="utf-8",
    )
    projet = tmp_path / "projet"
    (projet / "forge").mkdir(parents=True)
    (projet / "forge" / "matrice-droits.json").write_text(json.dumps(_MATRICE), encoding="utf-8")
    return site


def _sessions(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, url: str) -> None:
    paires = []
    for role in ("admin", "lecteur"):
        chemin = tmp_path / f"session-{role}.json"
        chemin.write_text(json.dumps({"cookies": [], "origins": [
            {"origin": url, "localStorage": [{"name": "role", "value": role}]}
        ]}), encoding="utf-8")
        paires.append(f"{role}={chemin}")
    monkeypatch.setenv("FORGE_TESTS_QUALIF_STORAGE_STATES", ",".join(paires))


def _jouer_droits(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, garde: str, ecriture: bool
) -> gestes.SortieAdaptateur:
    site = _instance_a_roles(tmp_path, garde)
    with _servir(site) as url:
        monkeypatch.setenv("FORGE_TESTS_QUALIF_URL", url)
        _sessions(monkeypatch, tmp_path, url)
        if ecriture:
            monkeypatch.setenv(gestes.VARIABLE_ECRITURE, "1")
        return gestes.analyser(tmp_path / "projet")


_SANS_GARDE = "/* Défaut planté (TF-3034) : le lien de suppression est montré à tous les rôles. */"
_AVEC_GARDE = "if (role !== 'admin') document.getElementById('supprimer-1').remove();"


def test_FIXTURE_ROUGE_droits_le_lecteur_voit_la_suppression_et_son_clic_aboutit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sortie = _jouer_droits(monkeypatch, tmp_path, _SANS_GARDE, ecriture=True)

    accomplies = [f for f in sortie.findings if f.classe == classes.ACTION_INTERDITE_ACCOMPLIE]
    assert [f.id for f in accomplies] == ["geste:g:/|lecteur|supprimer"], [
        (f.id, f.classe, f.message) for f in sortie.findings
    ]
    assert "lecteur" in accomplies[0].message and "→ 200" in accomplies[0].message
    assert sortie.verdict == "FAIL"
    assert sortie.surface["familles"]["g"]["statut"] == "exercee"


def test_FIXTURE_VERTE_droits_le_lecteur_ne_voit_pas_la_suppression(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sortie = _jouer_droits(monkeypatch, tmp_path, _AVEC_GARDE, ecriture=True)

    droits = sortie.surface["familles"]["g"]
    assert droits["statut"] == "exercee" and droits["verdict"] == "PASS", droits
    assert not [f for f in sortie.findings if f.id.startswith("geste:g:")]
    assert "aucun contrôle de l action montré" in droits["cas"][0]["motif"]


def test_droits_sans_ecriture_declaree_le_lien_montre_est_signale_sans_etre_actionne(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sortie = _jouer_droits(monkeypatch, tmp_path, _SANS_GARDE, ecriture=False)

    (montre,) = [f for f in sortie.findings if f.id.startswith("geste:g:")]
    assert montre.classe == classes.ACTION_INTERDITE_MONTREE and montre.severite == "signale"
    assert gestes.VARIABLE_ECRITURE in montre.message


def test_droits_sans_matrice_ou_sans_deux_roles_la_famille_est_non_exercee(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    site = _instance_a_roles(tmp_path, _SANS_GARDE)
    with _servir(site) as url:
        monkeypatch.setenv("FORGE_TESTS_QUALIF_URL", url)
        sortie = gestes.analyser(tmp_path / "projet")

    droits = sortie.surface["familles"]["g"]
    assert droits["statut"] == "non_exercee" and droits["verdict"] == "SKIP"
    assert "FORGE_TESTS_QUALIF_STORAGE_STATES" in droits["motif"]


# --- Lecture des parcours du produit (TF-3028) ---------------------------------------------------

_PARCOURS_QUI_TRIE = '''"""Parcours autonome du produit : il ouvre la table et la trie par plat."""
import argparse

from playwright.sync_api import sync_playwright

analyseur = argparse.ArgumentParser()
analyseur.add_argument("--portail", required=True)
options = analyseur.parse_args()

with sync_playwright() as pw:
    nav = pw.chromium.launch()
    ctx = nav.new_context()
    page = ctx.new_page()
    page.goto(options.portail + "/tri.html", wait_until="networkidle")
    page.get_by_role("button", name="Plat").click()
    ctx.close()
    nav.close()
'''


def test_le_parcours_du_produit_est_lu_par_famille(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    script = tmp_path / "parcours.py"
    script.write_text(_PARCOURS_QUI_TRIE, encoding="utf-8")
    site = tmp_path / "site"
    site.mkdir()
    shutil.copyfile(BANCS / "banc-vert" / "qualif-web" / "tri.html", site / "tri.html")
    (site / "index.html").write_text(
        '<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>Accueil</title></head>'
        "<body><h1>Accueil</h1></body></html>",
        encoding="utf-8",
    )
    projet = tmp_path / "projet"
    projet.mkdir()
    with _servir(site) as url:
        monkeypatch.setenv("FORGE_TESTS_QUALIF_URL", url)
        monkeypatch.setenv(
            parcours_python.VARIABLE, f'"{sys.executable}" "{script}" --portail {url}'
        )
        sortie = gestes.analyser(projet)

    familles = sortie.surface["familles"]
    # L écran du tri n est lié depuis aucune page : c est le parcours du produit qui l amène.
    assert familles["a3"]["statut"] == "exercee" and "/tri.html" in familles["a3"]["ecrans"]
    assert familles["a3"]["parcours_du_produit"]["gestes"] >= 1, familles["a3"]
    assert familles["a4"]["parcours_du_produit"]["gestes"] == 0
    assert "non lisible" in familles["h3"]["parcours_du_produit"]["lecture"]


# --- Jugements purs -------------------------------------------------------------------------------


def test_juger_tri_distingue_le_tri_le_tri_absent_et_la_colonne_non_jugeable() -> None:
    avant = ["Poke bowl", "Lasagnes", "Tartiflette", "Couscous"]
    triee = ["Couscous", "Lasagnes", "Poke bowl", "Tartiflette"]

    assert gestes.juger_tri(avant, [triee])[0] == "juge"
    assert gestes.juger_tri(avant, [avant, avant])[0] == "defaut"
    assert gestes.juger_tri(["a", "a", "b"], [["a", "a", "b"]])[0] == "non_juge"
    assert gestes.juger_tri(avant, [triee[:3]])[0] == "defaut"
    assert gestes.ordre(["2", "10", "1 315,40"]) == "croissant"
    assert gestes.ordre(["05/12/2026", "01/01/2026"]) == "decroissant"


def test_fautes_de_format_selon_la_langue_du_document() -> None:
    assert gestes.fautes_de_format("Total : 1 315,40 € et 12,5 %", "fr") == []
    assert gestes.fautes_de_format("Total : 1,315.40 €", "fr") == ["1,315.40 €"]
    assert gestes.fautes_de_format("Total : €1,315.40", "en") == []
    assert gestes.fautes_de_format("Total : 1 315,40 €", "en") == ["1 315,40 €"]
    assert gestes.fautes_de_format("Livrée le 12/25/2026", "fr") == ["12/25/2026"]
    assert gestes.fautes_de_format("Delivered on 5 décembre 2026", "en") == ["5 décembre 2026"]
    assert gestes.fautes_de_format("1,315.40 €", "xx") == []


# --- Le pan est appelable, et son chapitre se dérive ----------------------------------------------


def test_le_pan_est_declare_appelable_et_son_chapitre_range_par_ecran() -> None:
    assert "gestes" in PANS_ATTENDUS
    assert REGISTRE["gestes-familles"].PAN == "gestes"
    chapitre = next(c for c in surface.chapitres(REGISTRE) if c["code"] == "F10")
    assert chapitre["pans"] == ["gestes"] and chapitre["decoupe"] == "ecran"
    ident = "geste:a3:/tri.html|#table-tri|colonne 1"
    assert surface.sous_chapitre("ecran", ident) == ("écran /tri.html", True)
    assert {f["classe"] for f in gestes.FAMILLES.values()} <= classes.CLASSES

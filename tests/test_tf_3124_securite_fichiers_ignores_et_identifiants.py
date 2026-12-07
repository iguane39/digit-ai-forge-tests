"""TF-3124 — le pan sécurité lisait des fichiers ignorés et nommait un constat avec un secret.

Deux défauts, une même racine : le rapport sécurité est versionné, et rien de ce que git ne
versionne pas n'y entre, ni rien de ce qui compose une valeur secrète.

  1. `perimetre_exclu_git` (TF-1767, TF-2654) ne retirait que des DOSSIERS. Un `.env` ignoré (ligne
     20 du `.gitignore` de la forge) était copié pour les oracles délégués : gitleaks et semgrep le
     lisaient, et leurs constats entraient au rapport.
  2. `oracle-secrets` publie son lieu sous la forme `fichier:ligne · 4 premiers caractères…`. Le
     pan recopiait ce `where` entier dans l'identifiant du constat : deux constats
     `securite:secrets` portaient le début du secret dans le rapport JSON versionné.

Preuves, dans les deux sens :
  - ROUGE avant la correction, VERTE après : un secret planté dans un fichier ignoré n'atteint pas
    les oracles ; l'identifiant et la localisation d'un constat ne portent aucun caractère de la
    valeur ;
  - VERTE avant et après : un secret du code versionné reste détecté, deux secrets de lignes
    différentes gardent deux identifiants distincts, un oracle sans fragment n'est pas touché,
    hors dépôt git rien ne change. Le fichier réclamé par son nom dans `FORGE_TESTS_INCLURE` est
    jugé de nouveau, seul (rouge avant : son voisin ignoré l'était aussi).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from forge_tests import exclusions
from forge_tests.adaptateurs import securite

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git absent du poste")

_SECRET = "AKIAIOSFODNN7EXAMPLE"
#: Ce que l'oracle publie de la valeur (`val.slice(0, 4) + '…'`, oracle-secrets.mjs).
_FRAGMENT = _SECRET[:4]
#: Deux fichiers ignorés isolément : l'exemple de la consigne, et un fichier de code local.
_FICHIERS_IGNORES = (".env", "config.local.py")


@pytest.fixture(autouse=True)
def environnement_propre(monkeypatch):
    monkeypatch.delenv("FORGE_TESTS_SOURCES", raising=False)
    monkeypatch.delenv("FORGE_TESTS_INCLURE", raising=False)
    exclusions._CACHE_GIT.clear()


def _registre(racine: Path) -> Path:
    racine.mkdir(parents=True, exist_ok=True)
    (racine / "oracle-secrets.mjs").write_text("", encoding="utf-8")
    return racine


def _produit(
    racine: Path,
    *,
    secret_dans_le_produit: bool,
    depot_git: bool = True,
    avec_fichiers_ignores: bool = True,
) -> Path:
    """Un produit dont le `.gitignore` écarte deux FICHIERS, tous deux porteurs d'un secret.

    `avec_fichiers_ignores=False` : le même produit sans ces deux fichiers, pour les cas VERTS qui
    doivent passer avant la correction comme après.
    """
    (racine / "app").mkdir(parents=True)
    ligne = f'CLE = "{_SECRET}"\n' if secret_dans_le_produit else "CLE = os.environ['CLE']\n"
    (racine / "app" / "config.py").write_text(ligne, encoding="utf-8")
    for nom in _FICHIERS_IGNORES if avec_fichiers_ignores else ():
        (racine / nom).write_text(f'CLE = "{_SECRET}"\n', encoding="utf-8")
    (racine / ".gitignore").write_text(
        "".join(f"{n}\n" for n in _FICHIERS_IGNORES), encoding="utf-8"
    )
    if depot_git:
        subprocess.run(["git", "init", "-q", str(racine)], check=True)
    exclusions._CACHE_GIT.clear()
    return racine


def _oracle_secrets(script: Path, scan: Path) -> dict:
    """Rejoue le contrat d'`oracle-secrets` sur CE QU'IL REÇOIT : `lieu:ligne · fragment…`."""
    findings = []
    for fichier in sorted(Path(scan).rglob("*")):
        if not fichier.is_file():
            continue
        for numero, ligne in enumerate(
            fichier.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1
        ):
            if _SECRET in ligne:
                findings.append({
                    "sev": "bloquant",
                    "msg": "gitleaks generic-api-key : secret probable",
                    "where": f"{fichier}:{numero} · {_FRAGMENT}…",
                })
    return {"verdict": "FAIL" if findings else "PASS", "findings": findings, "non_juge": []}


def _analyser(cible: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(securite, "_racine_oracles", lambda: _registre(tmp_path / "oracles"))
    monkeypatch.setattr(securite, "_lancer", _oracle_secrets)
    return securite.analyser(cible)


def _localisations(sortie) -> list[str]:
    return sorted(f.localisation.replace("\\", "/") for f in sortie.findings)


def _lieu(texte: str) -> str:
    """Le lieu `chemin:ligne`, sans le fragment de valeur que l'oracle y joint (TF-3124).

    Les cas VERTS jugent le lieu seul : ils passent avant la correction comme après.
    """
    return texte.replace("\\", "/").split(" ·", 1)[0]


# --- 1. les fichiers ignorés par git ------------------------------------------------------------


def test_un_secret_dans_un_fichier_ignore_par_git_n_atteint_pas_les_oracles(tmp_path, monkeypatch):
    """ROUGE avant : 2 constats bloquants (`.env`, `config.local.py`). VERT après : aucun."""
    cible = _produit(tmp_path / "produit", secret_dans_le_produit=False)

    sortie = _analyser(cible, tmp_path, monkeypatch)

    assert sortie.findings == [], _localisations(sortie)
    assert sortie.verdict == "PASS"


def test_l_exclusion_des_fichiers_se_dit_au_non_juge(tmp_path, monkeypatch):
    """Une exclusion muette est un angle mort : le fichier est nommé, la réclamation aussi."""
    cible = _produit(tmp_path / "produit", secret_dans_le_produit=False)

    sortie = _analyser(cible, tmp_path, monkeypatch)

    mesures = [ligne for ligne in sortie.non_juge if "fichier(s) ignoré(s) par git" in ligne]
    assert mesures, sortie.non_juge
    for nom in _FICHIERS_IGNORES:
        assert nom in mesures[0], mesures[0]
    assert "2 fichier(s)" in mesures[0]
    assert "FORGE_TESTS_INCLURE" in mesures[0]
    # Aucune valeur n'entre dans cette phrase, seulement des chemins.
    assert _FRAGMENT not in mesures[0]


def test_un_vrai_secret_du_code_versionne_reste_detecte(tmp_path, monkeypatch):
    """VERT avant et après : on n'a pas acheté du silence."""
    cible = _produit(
        tmp_path / "produit", secret_dans_le_produit=True, avec_fichiers_ignores=False
    )

    sortie = _analyser(cible, tmp_path, monkeypatch)

    assert sortie.verdict == "FAIL"
    localisations = [_lieu(f.localisation) for f in sortie.findings]
    assert len(localisations) == 1, localisations
    assert localisations[0].endswith("app/config.py:1"), localisations


def test_le_fichier_reclame_par_son_nom_est_juge_de_nouveau(tmp_path, monkeypatch):
    """Le geste explicite du projet (`FORGE_TESTS_INCLURE`) réintègre le fichier au scan."""
    cible = _produit(tmp_path / "produit", secret_dans_le_produit=False)
    monkeypatch.setenv("FORGE_TESTS_INCLURE", ".env")
    exclusions._CACHE_GIT.clear()

    sortie = _analyser(cible, tmp_path, monkeypatch)

    assert len(sortie.findings) == 1, _localisations(sortie)
    assert _lieu(sortie.findings[0].localisation).endswith("/.env:1")
    assert sortie.verdict == "FAIL"


def test_hors_depot_git_rien_ne_change(tmp_path, monkeypatch):
    """Sans dépôt git, aucune information : les fichiers restent soumis à la politique du pan."""
    cible = _produit(tmp_path / "produit", secret_dans_le_produit=False, depot_git=False)

    sortie = _analyser(cible, tmp_path, monkeypatch)

    assert len(sortie.findings) == len(_FICHIERS_IGNORES)


def test_les_listes_d_exclusions_distinguent_dossiers_et_fichiers(tmp_path):
    """`ignores_git` reste la liste des DOSSIERS de TF-1767 ; les fichiers ont la leur."""
    cible = _produit(tmp_path / "produit", secret_dans_le_produit=False)
    (cible / "amont").mkdir()
    (cible / "amont" / "x.py").write_text("x = 1\n", encoding="utf-8")
    (cible / ".gitignore").write_text(".env\nconfig.local.py\namont/\n", encoding="utf-8")
    exclusions._CACHE_GIT.clear()

    assert exclusions.ignores_git(cible) == ["amont"]
    assert sorted(exclusions.fichiers_ignores_git(cible)) == [".env", "config.local.py"]
    assert exclusions.fichier_ignore_par_git(cible / ".env", cible)
    # Un fichier versionnable, ou sous un dossier ignoré (le cas de `ignore_par_git`), n'en est pas.
    assert not exclusions.fichier_ignore_par_git(cible / "app" / "config.py", cible)
    assert not exclusions.fichier_ignore_par_git(cible / "amont" / "x.py", cible)
    assert exclusions.ignore_par_git(cible / "amont" / "x.py", cible)
    # Le filtre de dossiers des autres pans ne s'élargit pas aux fichiers (TF-1767 inchangé).
    assert not exclusions.ignore_par_git(cible / ".env", cible)


# --- 2. l'identifiant d'un constat ne porte aucune partie de la valeur ---------------------------


def test_l_identifiant_et_la_localisation_ne_portent_aucun_caractere_de_la_valeur(
    tmp_path, monkeypatch
):
    """ROUGE avant : `securite:secrets:<chemin>:1 · AKIA…`. VERT après : `<chemin>:1` seul."""
    cible = _produit(
        tmp_path / "produit", secret_dans_le_produit=True, avec_fichiers_ignores=False
    )

    sortie = _analyser(cible, tmp_path, monkeypatch)

    assert len(sortie.findings) == 1
    constat = sortie.findings[0]
    for champ in (constat.id, constat.localisation, constat.message):
        assert _FRAGMENT not in champ, champ
        assert "…" not in champ, champ
    identifiant = constat.id.replace("\\", "/")
    assert identifiant.startswith("securite:secrets:")
    assert identifiant.endswith("/app/config.py:1"), identifiant


def test_deux_secrets_de_lignes_differentes_gardent_deux_identifiants(tmp_path, monkeypatch):
    """VERT avant et après : retirer le fragment ne fait pas fusionner deux constats distincts."""
    cible = _produit(
        tmp_path / "produit", secret_dans_le_produit=True, avec_fichiers_ignores=False
    )
    (cible / "app" / "config.py").write_text(
        f'A = "{_SECRET}"\nB = 2\nC = "{_SECRET}"\n', encoding="utf-8"
    )
    exclusions._CACHE_GIT.clear()

    sortie = _analyser(cible, tmp_path, monkeypatch)

    identifiants = sorted(_lieu(f.id).rsplit("/", 1)[-1] for f in sortie.findings)
    assert identifiants == ["config.py:1", "config.py:3"], identifiants


def test_un_lieu_sans_fragment_garde_son_identifiant(tmp_path, monkeypatch):
    """VERT avant et après : un oracle qui ne publie pas de fragment (SAST) n'est pas touché."""
    cible = _produit(
        tmp_path / "produit", secret_dans_le_produit=True, avec_fichiers_ignores=False
    )

    def _sast(script: Path, scan: Path) -> dict:
        return {
            "verdict": "FAIL",
            "findings": [
                {"sev": "bloquant", "msg": "semgrep x", "where": f"{scan}/app/config.py:1"}
            ],
            "non_juge": [],
        }

    registre = _registre(tmp_path / "oracles")
    (registre / "oracle-sast.mjs").write_text("", encoding="utf-8")
    monkeypatch.setattr(securite, "_racine_oracles", lambda: registre)
    monkeypatch.setattr(securite, "_lancer", _sast)

    sortie = securite.analyser(cible)

    sast = [f for f in sortie.findings if f.id.startswith("securite:sast:")]
    assert sast, [f.id for f in sortie.findings]
    assert _lieu(sast[0].id).endswith("/app/config.py:1"), sast[0].id

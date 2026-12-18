"""TF-3273 — le rapport ne recopie jamais une valeur lue dans un fichier d'environnement du produit.

Le 16/12/2026, une session a lu, dans le rapport d'un audit, la valeur d'une clé du `.env` d'un
produit (`OVH_AI_ENDPOINTS_MODEL`) ; un nom de modèle ici, mais le même mécanisme recopierait une
clé secrète. Le pan `prompts` lit les fichiers dont le suffixe est `.env` (`backend.env`,
`audit.env`) comme n'importe quel texte : la valeur entre au rapport par l'identifiant de
l'élément (`modele:<valeur>`), sa description, son constat d'alias et sa localisation.

La décision (R-58, « A20 » du 18/12/2026) : le rapport n'inscrit que le NOM de la clé, jamais sa
valeur. La fixture ROUGE est un faux produit dont les fichiers d'environnement portent une valeur
assemblée à l'EXÉCUTION (aucune copie littérale dans ce fichier) : elle ne doit apparaître nulle
part dans le rapport. Les fixtures VERTES prouvent que ce que la règle ne doit pas casser reste
vrai : un alias dans un fichier d'environnement reste un constat (sous le nom de la clé), un nom
épinglé n'en est pas un, un cas du corpus qui cite le modèle l'exerce, et un nom écrit dans le
code garde son nom.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from forge_tests import __main__ as cli
from forge_tests import exclusions
from forge_tests.adaptateurs import prompts

CLE = "OVH_AI_ENDPOINTS_MODEL"
CLE_SECRETE = "OVH_AI_ENDPOINTS_ACCESS_TOKEN"

# Assemblées à l'exécution : la valeur ne vit nulle part en clair dans ce fichier, ni dans un
# fichier que cet arbre versionne.
ALIAS = "gpt-" + "oss-" + "essai" + "-3273"
EPINGLE = "claude-" + "sonnet-" + "4-5-" + "20250929"
SECRET = "sk-" + "ant-" + "api03-" + "ESSAI3273" + "ZZ0123456789"

# Les noms sous lesquels un produit range un fichier d'environnement : tous sont à juger.
FICHIERS_ENV = (
    ".env",
    ".env.local",
    ".env.forge-tests",
    "backend.env",
    "config/production.env",
    "forge/etapes/tests/audit.env",
)


def _ecrire(racine: Path, relatif: str, contenu: str) -> None:
    chemin = racine / relatif
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(contenu, encoding="utf-8")


def _produit(tmp_path: Path, modele: str, *, git: bool) -> Path:
    racine = tmp_path / "produit"
    _ecrire(racine, "app/__init__.py", "")
    _ecrire(racine, "pyproject.toml", '[project]\nname = "p"\ndependencies = ["httpx"]\n')
    for nom in FICHIERS_ENV:
        _ecrire(
            racine,
            nom,
            f'{CLE}="{modele}"\n{CLE_SECRETE}={SECRET}\nMODEL={modele}\n',
        )
    if git:
        subprocess.run(["git", "init", "-q", str(racine)], check=True)
        # `-f` : un `.env` est ignoré par le produit en pratique ; ici on le SUIT, le pire cas.
        subprocess.run(["git", "-C", str(racine), "add", "-f", "-A"], check=True)
    exclusions._CACHE_GIT.clear()
    exclusions._CACHE_SUIVIS.clear()
    return racine


@pytest.fixture(autouse=True)
def _environnement_isole(monkeypatch: pytest.MonkeyPatch) -> None:
    """`charger_env` pose dans l'environnement les clés non secrètes du produit : isolées ici."""
    monkeypatch.setattr(os, "environ", dict(os.environ))


def _rapport_texte(racine: Path) -> str:
    return json.dumps(cli.analyser(racine, ["prompts"]), ensure_ascii=False)


@pytest.mark.parametrize("git", [False, True], ids=["hors-git", "fichiers-suivis"])
def test_rouge_la_valeur_d_un_fichier_d_environnement_n_entre_pas_au_rapport(
    tmp_path: Path, git: bool
) -> None:
    if git and shutil.which("git") is None:
        pytest.skip("git absent du poste")
    texte = _rapport_texte(_produit(tmp_path, ALIAS, git=git))
    assert ALIAS not in texte, (
        f"la valeur lue dans un fichier d'environnement figure {texte.count(ALIAS)} fois au rapport"
    )
    assert SECRET not in texte


@pytest.mark.parametrize("git", [False, True], ids=["hors-git", "fichiers-suivis"])
def test_rouge_le_rapport_nomme_la_cle_et_jamais_sa_valeur(tmp_path: Path, git: bool) -> None:
    if git and shutil.which("git") is None:
        pytest.skip("git absent du poste")
    texte = _rapport_texte(_produit(tmp_path, ALIAS, git=git))
    assert f"modele:{CLE}" in texte


def test_rouge_la_cli_ne_publie_pas_la_valeur_sur_stdout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    racine = _produit(tmp_path, ALIAS, git=False)
    cli.main([str(racine), "--pans", "prompts", "--json", "--sans-dashboard"])
    sorties = capsys.readouterr()
    assert ALIAS not in sorties.out
    assert SECRET not in sorties.out + sorties.err


def test_vert_un_alias_dans_un_fichier_d_environnement_reste_un_constat(tmp_path: Path) -> None:
    """Le constat d'alias (défaut de reproductibilité) survit, sous le nom de la clé."""
    racine = _produit(tmp_path, ALIAS, git=False)
    sortie = prompts.analyser(racine)
    alias = [f for f in sortie.findings if f.classe == "modele-non-epingle"]
    assert {f.id for f in alias} == {f"modele:{CLE}", "modele:MODEL"}
    assert sortie.verdict == "FAIL"
    assert ALIAS not in json.dumps([f.message for f in alias], ensure_ascii=False)


def test_vert_un_nom_epingle_dans_un_fichier_d_environnement_n_est_pas_un_constat(
    tmp_path: Path,
) -> None:
    racine = _produit(tmp_path, EPINGLE, git=False)
    assert {e.id for e in prompts.inventaire(racine)} == {f"modele:{CLE}", "modele:MODEL"}
    assert [f for f in prompts.analyser(racine).findings if f.classe == "modele-non-epingle"] == []
    assert EPINGLE not in _rapport_texte(racine)


def test_vert_un_cas_du_corpus_qui_cite_le_modele_exerce_l_element_de_la_cle(
    tmp_path: Path,
) -> None:
    racine = _produit(tmp_path, EPINGLE, git=False)
    _ecrire(
        racine,
        "evals/cas.jsonl",
        json.dumps({"modele": EPINGLE, "question": "Où est ma commande ?"}) + "\n",
    )
    assert f"modele:{CLE}" in prompts.exerces(racine)


def test_vert_un_nom_ecrit_dans_le_code_garde_son_nom(tmp_path: Path) -> None:
    """La règle vise les fichiers d'environnement : le code versionné reste inventorié par nom."""
    racine = _produit(tmp_path, EPINGLE, git=False)
    _ecrire(racine, "app/client.py", f'MODELE = "{EPINGLE}"\n')
    assert f"modele:{EPINGLE}" in {e.id for e in prompts.inventaire(racine)}

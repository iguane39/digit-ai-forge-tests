"""TF-3046 — un prénom d'un référentiel JSON n'est pas un alias de modèle Claude.

Le 03/12/2026, `backend/app/referentiels/prenoms_genre.json` d'un produit (13 373 prénoms INSEE,
dont « claude-francois ») a fait inventorier un modèle inexistant au pan `prompts` : deux constats
`modele-non-epingle` faux sur 119 et un élément fantôme (21 -> 22 éléments). Le défaut est de classe
`oracle-faux-positif`, récidive de TF-1056 à TF-1061 : la fixture VERTE est le prénom dans une liste
de données ; les fixtures ROUGES sont les vrais appels (clé `model`, variable d'environnement,
constante de code), qui doivent continuer d'accuser.
"""

from __future__ import annotations

import json
from pathlib import Path

from forge_tests.adaptateurs import prompts

ALIAS = "claude-sonnet-4-5"
EPINGLE = "claude-sonnet-4-5-20250929"


def _ecrire(racine: Path, relatif: str, contenu: str) -> Path:
    chemin = racine / relatif
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(contenu, encoding="utf-8")
    return chemin


def _alias(racine: Path) -> list[str]:
    sortie = prompts.analyser(racine)
    return [f.id for f in sortie.findings if f.classe == "modele-non-epingle"]


def _modeles(racine: Path) -> list[str]:
    return [e.id for e in prompts.inventaire(racine) if e.id.startswith("modele:")]


# --- VERT : le prénom d'un référentiel de données ne devient pas un modèle ---------------------
def test_vert_un_prenom_dans_une_liste_de_prenoms_n_est_pas_un_modele(tmp_path: Path) -> None:
    prenoms = [{"prenom": "claude-francois", "genre": "M"}, {"prenom": "marie", "genre": "F"}]
    _ecrire(tmp_path, "backend/app/referentiels/prenoms_genre.json", json.dumps(prenoms))
    assert _modeles(tmp_path) == []
    assert _alias(tmp_path) == []


def test_vert_un_prenom_en_liste_nue_ou_en_cle_n_est_pas_un_modele(tmp_path: Path) -> None:
    _ecrire(tmp_path, "referentiels/liste.json", json.dumps(["claude-francois", "claude-alain"]))
    _ecrire(tmp_path, "referentiels/genre.json", json.dumps({"claude-francois": "M"}))
    _ecrire(tmp_path, "referentiels/nuit.jsonl", '{"prenom": "claude-marie"}\n')
    assert _modeles(tmp_path) == []
    assert _alias(tmp_path) == []


def test_vert_le_referentiel_ne_cree_pas_d_element_fantome(tmp_path: Path) -> None:
    """Avant : le pan passait de 21 à 22 éléments inventoriés pour un modèle inexistant."""
    _ecrire(tmp_path, "prompts/assistant.prompt", "Tu réponds à une question sur une commande.\n")
    avant = len(prompts.inventaire(tmp_path))
    _ecrire(tmp_path, "referentiels/prenoms.json", json.dumps({"prenoms": ["claude-francois"]}))
    assert len(prompts.inventaire(tmp_path)) == avant == 1


# --- ROUGE : les vrais appels de modèle restent accusés ----------------------------------------
def test_rouge_un_alias_sous_une_cle_model_reste_accuse(tmp_path: Path) -> None:
    _ecrire(tmp_path, "config.json", json.dumps({"model": ALIAS}))
    assert _modeles(tmp_path) == [f"modele:{ALIAS}"]
    assert _alias(tmp_path) == [f"modele:{ALIAS}"]


def test_rouge_un_alias_dans_une_variable_d_environnement_reste_accuse(tmp_path: Path) -> None:
    _ecrire(tmp_path, "settings.json", json.dumps({"env": {"ANTHROPIC_MODEL": ALIAS}}))
    assert _alias(tmp_path) == [f"modele:{ALIAS}"]


def test_rouge_une_liste_sous_une_cle_de_modeles_reste_accusee(tmp_path: Path) -> None:
    _ecrire(tmp_path, "config.json", json.dumps({"modeles": [ALIAS, "gpt-4o-latest"]}))
    assert _alias(tmp_path) == sorted([f"modele:{ALIAS}", "modele:gpt-4o-latest"])


def test_rouge_un_alias_en_jsonl_sous_la_cle_modele_reste_accuse(tmp_path: Path) -> None:
    _ecrire(tmp_path, "evals/cas.eval.jsonl", json.dumps({"cas": "c1", "modele": ALIAS}) + "\n")
    assert _alias(tmp_path) == [f"modele:{ALIAS}"]


def test_rouge_une_constante_de_code_reste_accusee(tmp_path: Path) -> None:
    _ecrire(tmp_path, "app/llm.py", f'MODELE = "{ALIAS}"\n')
    assert _alias(tmp_path) == [f"modele:{ALIAS}"]


def test_un_modele_epingle_se_lit_meme_hors_d_une_cle_de_modele(tmp_path: Path) -> None:
    """Une forme datée est un identifiant publié : elle reste inventoriée où qu'elle soit."""
    _ecrire(tmp_path, "liste.json", json.dumps([EPINGLE]))
    assert _modeles(tmp_path) == [f"modele:{EPINGLE}"]
    assert _alias(tmp_path) == []


def test_un_json_illisible_retombe_sur_la_lecture_par_motif(tmp_path: Path) -> None:
    """Aucun vrai positif perdu : un JSON à commentaires garde l'ancien motif."""
    _ecrire(tmp_path, "config.json", f'// commentaire\n{{"model": "{ALIAS}"}}\n')
    assert _alias(tmp_path) == [f"modele:{ALIAS}"]

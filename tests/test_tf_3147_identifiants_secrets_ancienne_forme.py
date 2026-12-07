"""TF-3147 — une contestation de l'ancienne forme d'un constat `securite:secrets` s'applique.

Fait. Depuis TF-3124, l'identifiant d'un constat `securite:secrets` est `…:ligne`, plus
`…:ligne · AKIA…` (le début de la valeur détectée n'entre plus au rapport versionné). Le premier
effet : une ligne de `forge/constats-contestes.jsonl` écrite sous l'ancienne forme ne vise plus
aucun constat, et le constat qu'elle écartait revient au décompte. Le second : retirer le fragment
fait fusionner deux alertes d'un même fichier que `oracle-secrets` publie SANS numéro de ligne
(`fichier · AKIAIO…`, `fichier · wJal…`), qui ne se distinguaient plus que par ce fragment.

Deux volets, une preuve dans chaque sens.

  1. `declarations.charger` ramène l'ancienne forme à la nouvelle (le fragment ` · xxxx…` d'un
     constat `securite:secrets` est retiré) et publie ce que le projet avait écrit
     (`constat_ecrit`). ROUGE avant : la déclaration ancienne reste inconnue, le constat reste au
     décompte. VERTE avant et après : la nouvelle forme sert, un autre constat n'est pas servi
     par erreur, un identifiant d'un autre pan qui porte ` · ` n'est pas touché.
  2. `securite.analyser` donne 2 identifiants distincts à 2 alertes d'un même fichier sans numéro
     de ligne, sans aucun fragment de valeur. ROUGE avant : un seul identifiant. VERTE avant et
     après : une alerte seule garde son identifiant sans suffixe, deux alertes de lignes
     différentes gardent les leurs, les identifiants sont les mêmes d'une passe à l'autre.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from forge_tests import declarations, exclusions
from forge_tests.adaptateurs import securite

JOUR = dt.date(2026, 12, 7)
FRAGMENT = "AKIA"


# --- 1. la déclaration d'ancienne forme -------------------------------------------------------


def _ecrire(racine: Path, lignes: list[dict]) -> None:
    preuve = racine / "tests" / "test_config.py"
    preuve.parent.mkdir(parents=True, exist_ok=True)
    preuve.write_text("def test_a():\n    pass\n", encoding="utf-8")
    dossier = racine / "forge"
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / "constats-contestes.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in lignes) + "\n", encoding="utf-8"
    )


def _declaration(constat: str, **en_plus: str) -> dict:
    return {
        "constat": constat,
        "motif": "conteste",
        "preuve": "tests/test_config.py",
        "par": "equipe-api",
        "date": "2026-11-16",
        "explication": "valeur de fixture, aucun service réel",
        **en_plus,
    }


def _finding(identifiant: str) -> dict:
    return {
        "id": identifiant,
        "pan": "securite",
        "classe": "securite",
        "localisation": identifiant.split(":", 2)[2],
        "message": "[secrets] gitleaks generic-api-key : secret probable",
        "severite": "bloquant",
        "risque": 40,
    }


def _rapport(findings: list[dict]) -> dict:
    return {
        "findings": findings,
        "bandes_de_risque": {"critique": 0, "standard": len(findings), "differe": 0,
                             "non_cote": 0},
        "actions": [],
        "verdict": "FAIL",
    }


def _ecartes(rapport: dict) -> list[str]:
    return [f["id"] for f in rapport["findings"] if declarations.est_ecarte(f)]


NOUVEAU = "securite:secrets:C:\\produit\\app\\config.py:1"
ANCIEN = f"{NOUVEAU} · {FRAGMENT}…"


def test_rouge_une_contestation_de_l_ancienne_forme_suit_son_constat(tmp_path: Path) -> None:
    """ROUGE avant : la déclaration `…:1 · AKIA…` est inconnue, le constat reste au décompte."""
    _ecrire(tmp_path, [_declaration(f"securite/{ANCIEN}")])

    rapport = declarations.appliquer(_rapport([_finding(NOUVEAU)]), tmp_path, JOUR)

    assert _ecartes(rapport) == [NOUVEAU]
    assert rapport["declarations"]["inconnues"] == []
    assert rapport["declarations"]["compte"]["constats_ecartes"] == 1


def test_rouge_la_forme_courte_sans_pan_se_ramene_de_meme(tmp_path: Path) -> None:
    _ecrire(tmp_path, [_declaration(ANCIEN)])

    rapport = declarations.appliquer(_rapport([_finding(NOUVEAU)]), tmp_path, JOUR)

    assert _ecartes(rapport) == [NOUVEAU]


def test_rouge_une_contestation_ancienne_sans_numero_de_ligne_suit_son_constat(
    tmp_path: Path,
) -> None:
    sans_ligne = "securite:secrets:C:\\produit\\app\\config.py"
    _ecrire(tmp_path, [_declaration(f"securite/{sans_ligne} · AKIAIO…")])

    rapport = declarations.appliquer(_rapport([_finding(sans_ligne)]), tmp_path, JOUR)

    assert _ecartes(rapport) == [sans_ligne]


def test_rouge_le_rapport_dit_ce_que_le_projet_avait_ecrit(tmp_path: Path) -> None:
    """Rien ne se réécrit en silence : la forme écrite par le projet reste lisible au rapport."""
    _ecrire(tmp_path, [_declaration(f"securite/{ANCIEN}")])

    rapport = declarations.appliquer(_rapport([_finding(NOUVEAU)]), tmp_path, JOUR)

    (entree,) = rapport["declarations"]["entrees"]
    assert entree["constat"] == f"securite/{NOUVEAU}"
    assert entree["constat_ecrit"] == f"securite/{ANCIEN}"


def test_vert_la_nouvelle_forme_sert_toujours_et_ne_porte_pas_de_constat_ecrit(
    tmp_path: Path,
) -> None:
    _ecrire(tmp_path, [_declaration(f"securite/{NOUVEAU}")])

    rapport = declarations.appliquer(_rapport([_finding(NOUVEAU)]), tmp_path, JOUR)

    assert _ecartes(rapport) == [NOUVEAU]
    (entree,) = rapport["declarations"]["entrees"]
    assert entree.get("constat_ecrit", "") == ""


def test_vert_la_nouvelle_forme_ne_sert_pas_une_autre_ligne(tmp_path: Path) -> None:
    """VERT avant et après : la ligne 1 contestée n'écarte pas la ligne 3."""
    autre = "securite:secrets:C:\\produit\\app\\config.py:3"
    _ecrire(tmp_path, [_declaration(f"securite/{NOUVEAU}")])

    rapport = declarations.appliquer(
        _rapport([_finding(NOUVEAU), _finding(autre)]), tmp_path, JOUR
    )

    assert _ecartes(rapport) == [NOUVEAU]


def test_rouge_une_contestation_de_l_ancienne_forme_ne_sert_pas_une_autre_ligne(
    tmp_path: Path,
) -> None:
    """Ramener la forme ne généralise pas : la ligne 1 contestée n'écarte pas la ligne 3."""
    autre = "securite:secrets:C:\\produit\\app\\config.py:3"
    _ecrire(tmp_path, [_declaration(f"securite/{ANCIEN}")])

    rapport = declarations.appliquer(
        _rapport([_finding(NOUVEAU), _finding(autre)]), tmp_path, JOUR
    )

    assert _ecartes(rapport) == [NOUVEAU]


def test_vert_un_identifiant_d_un_autre_pan_qui_porte_un_separateur_n_est_pas_touche(
    tmp_path: Path,
) -> None:
    """Seule la forme `securite:secrets` est ramenée : un ` · ` ailleurs reste dans l'identité."""
    autre = "securite/securite:sast:app/x.py:1 · detail…"
    _ecrire(tmp_path, [_declaration(autre)])

    rapport = declarations.appliquer(_rapport([]), tmp_path, JOUR)

    (entree,) = rapport["declarations"]["entrees"]
    assert entree["constat"] == autre
    assert rapport["declarations"]["inconnues"] == [autre]


def test_rouge_deux_contestations_anciennes_du_meme_fichier_sans_ligne_ne_se_devinent_pas(
    tmp_path: Path,
) -> None:
    """Sans le fragment, rien ne dit laquelle des deux alertes chaque ligne visait : la seconde
    est refusée comme doublon, et le rapport le dit, plutôt que d'être attribuée au hasard."""
    sans_ligne = "securite:secrets:C:\\produit\\app\\config.py"
    _ecrire(tmp_path, [
        _declaration(f"securite/{sans_ligne} · AKIAIO…"),
        _declaration(f"securite/{sans_ligne} · wJalrX…"),
    ])

    rapport = declarations.appliquer(
        _rapport([_finding(sans_ligne), _finding(f"{sans_ligne}#2")]), tmp_path, JOUR
    )

    assert _ecartes(rapport) == [sans_ligne]
    refusees = [e for e in rapport["declarations"]["entrees"] if e["statut"] == "refusee"]
    assert len(refusees) == 1 and "doublon" in refusees[0]["motif_du_refus"]


# --- 2. deux alertes sans numéro de ligne, deux identifiants -----------------------------------

_SECRET_A = "AKIAIOSFODNN7EXAMPLE"
_SECRET_B = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"

@pytest.fixture(autouse=True)
def environnement_propre(monkeypatch):
    monkeypatch.delenv("FORGE_TESTS_SOURCES", raising=False)
    monkeypatch.delenv("FORGE_TESTS_INCLURE", raising=False)
    exclusions._CACHE_GIT.clear()


def _produit(racine: Path, contenu: str) -> Path:
    (racine / "app").mkdir(parents=True)
    (racine / "app" / "config.py").write_text(contenu, encoding="utf-8")
    exclusions._CACHE_GIT.clear()
    return racine


def _analyser(cible: Path, tmp_path: Path, monkeypatch, oracle):
    registre = tmp_path / "oracles"
    registre.mkdir(parents=True, exist_ok=True)
    (registre / "oracle-secrets.mjs").write_text("", encoding="utf-8")
    monkeypatch.setattr(securite, "_racine_oracles", lambda: registre)
    monkeypatch.setattr(securite, "_lancer", oracle)
    return securite.analyser(cible)


def _oracle_sans_ligne(script: Path, scan: Path) -> dict:
    """`oracle-secrets` (scanner intégré, alerte HIGH) : `fichier · 6 premiers caractères…`."""
    findings = []
    for fichier in sorted(Path(scan).rglob("*.py")):
        texte = fichier.read_text(encoding="utf-8")
        for secret, etiquette in ((_SECRET_A, "AWS"), (_SECRET_B, "AWS secret")):
            if secret in texte:
                findings.append({
                    "sev": "bloquant",
                    "msg": f"secret probable : {etiquette}",
                    "where": f"{fichier} · {secret[:6]}…",
                })
    return {"verdict": "FAIL" if findings else "PASS", "findings": findings, "non_juge": []}


def _oracle_avec_ligne(script: Path, scan: Path) -> dict:
    findings = []
    for fichier in sorted(Path(scan).rglob("*.py")):
        for numero, ligne in enumerate(fichier.read_text(encoding="utf-8").splitlines(), 1):
            if _SECRET_A in ligne:
                findings.append({
                    "sev": "bloquant",
                    "msg": "gitleaks generic-api-key : secret probable",
                    "where": f"{fichier}:{numero} · {_SECRET_A[:4]}…",
                })
    return {"verdict": "FAIL" if findings else "PASS", "findings": findings, "non_juge": []}


def _ids(sortie) -> list[str]:
    return [f.id.replace("\\", "/") for f in sortie.findings]


def test_rouge_deux_alertes_d_un_meme_fichier_sans_ligne_gardent_deux_identifiants(
    tmp_path, monkeypatch
):
    """ROUGE avant : les deux alertes portent le même identifiant `securite:secrets:<fichier>`."""
    cible = _produit(tmp_path / "produit", f'A = "{_SECRET_A}"\nB = "{_SECRET_B}"\n')

    sortie = _analyser(cible, tmp_path, monkeypatch, _oracle_sans_ligne)

    identifiants = _ids(sortie)
    assert len(identifiants) == 2, identifiants
    assert len(set(identifiants)) == 2, identifiants
    for constat in sortie.findings:
        for champ in (constat.id, constat.localisation, constat.message):
            assert "AKIAIO" not in champ and "wJalrX" not in champ and "…" not in champ, champ
    assert all(i.startswith("securite:secrets:") and "app/config.py" in i for i in identifiants)


def test_rouge_les_deux_identifiants_sans_ligne_sont_les_memes_d_une_passe_a_l_autre(
    tmp_path, monkeypatch
):
    """Un identifiant sert de clé à une contestation : il ne dépend que du rang de l'alerte."""
    cible = _produit(tmp_path / "produit", f'A = "{_SECRET_A}"\nB = "{_SECRET_B}"\n')

    premiere = _ids(_analyser(cible, tmp_path, monkeypatch, _oracle_sans_ligne))
    seconde = _ids(_analyser(cible, tmp_path, monkeypatch, _oracle_sans_ligne))

    assert len(set(premiere)) == 2
    assert premiere == seconde


def test_vert_une_alerte_seule_sans_ligne_garde_un_identifiant_sans_suffixe(
    tmp_path, monkeypatch
):
    """VERT avant et après : le suffixe n'apparaît qu'au second constat du même lieu."""
    cible = _produit(tmp_path / "produit", f'A = "{_SECRET_A}"\n')

    sortie = _analyser(cible, tmp_path, monkeypatch, _oracle_sans_ligne)

    (identifiant,) = _ids(sortie)
    assert identifiant.endswith("/app/config.py"), identifiant


def test_vert_deux_alertes_de_lignes_differentes_gardent_leurs_identifiants_de_ligne(
    tmp_path, monkeypatch
):
    """VERT avant et après : un identifiant qui porte son numéro de ligne n'est pas suffixé."""
    cible = _produit(tmp_path / "produit", f'A = "{_SECRET_A}"\nB = 2\nC = "{_SECRET_A}"\n')

    sortie = _analyser(cible, tmp_path, monkeypatch, _oracle_avec_ligne)

    assert [i.rsplit("/", 1)[-1] for i in _ids(sortie)] == ["config.py:1", "config.py:3"]

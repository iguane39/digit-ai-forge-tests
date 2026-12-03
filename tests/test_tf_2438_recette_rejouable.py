"""TF-2438 (part de forge-tests) — une recette qui consomme un état borné se rejoue.

Décision du 12/11/2026 : « Une recette qui consomme un état borné dans le temps (budget, quota)
crée son propre état à chaque passage, ou déclare sa période de rejeu ; règle écrite au contrat de
recette et cas rouge (pilot et forge-tests). » Le pilot a écrit la règle
(`references/CONVENTION-RECETTES.md`) et son oracle (RJ1, RJ2). Ce fichier tient le pan `rejeu` de
forge-tests, en deux étages.

  1. LA LECTURE de la convention (mêmes règles RJ1 et RJ2 que l'oracle du pilot, paire rouge et
     verte) ;
  2. LE CAS ROUGE DU SECOND PASSAGE, joué pour de bon : une recette Python qui consomme un budget
     dans une base-fichier qui persiste (60 jetons sur 100). Rejouée deux fois sur la même base :

       - qui consomme le budget persistant sans rien déclarer  -> FAIL au second passage ;
       - qui crée son état (un client neuf) à chaque passage   -> PASS, deux passages verts ;
       - qui déclare sa période de rejeu (« période 24 h »)    -> PASS, second passage non jugé ;
       - qui déclare « état créé à chaque passage » sans le faire -> FAIL, déclaration contredite ;
       - sans le vocabulaire de la convention (le pilot ne la voit pas)
                                                                -> FAIL par le second passage ;
       - déjà rouge au premier passage                         -> FAIL, rejeu non jugé.

Le « budget » est un fichier JSON que la recette lit et réécrit : la base de recette qui garde son
état d'un passage à l'autre, sans réseau ni service.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from forge_tests import classes
from forge_tests.adaptateurs import PANS_ATTENDUS, REGISTRE, rejeu


@pytest.fixture(autouse=True)
def _memoire_propre(monkeypatch):
    rejeu.oublier()
    monkeypatch.delenv(rejeu.VARIABLE, raising=False)
    yield
    rejeu.oublier()


def _ecrire(racine: Path, relatif: str, texte: str) -> Path:
    chemin = racine / relatif
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(texte, encoding="utf-8")
    return chemin


# --- 1. La lecture de la convention -----------------------------------------------------------
CONSOMME = (
    "// recette : le client a un budget de 90 jetons sur 24 h glissantes\n"
    "assert.equal(appel().status, 429); // budget_exceeded\n"
)


def test_le_pan_est_au_registre_et_attendu() -> None:
    assert REGISTRE["recette-rejouable"] is rejeu
    assert "rejeu" in PANS_ATTENDUS
    assert rejeu.PAN == "rejeu" and rejeu.POUR_COUVRIR and rejeu.CHAPITRES


def test_rouge_un_budget_sans_declaration_est_refuse_avec_les_deux_remedes(tmp_path: Path) -> None:
    """RJ1 : le fichier de recette nomme un état borné sans déclarer son rejeu."""
    _ecrire(tmp_path, "tests/budget.test.mjs", CONSOMME)
    sortie = rejeu.analyser(tmp_path)
    assert sortie.verdict == "FAIL"
    (constat,) = [f for f in sortie.findings if f.id.startswith("rejeu:")]
    assert constat.classe == classes.RECETTE_NON_REJOUABLE and "RJ1" in constat.message
    assert "Rejeu : état créé à chaque passage" in constat.message
    assert "Rejeu : période 24 h" in constat.message


@pytest.mark.parametrize("ligne", [
    "// Rejeu : état créé à chaque passage", "# Rejeu : période 24 h",
    "# Rejeu : période 90 min (quota par heure)", "// Rejeu : etat cree a chaque passage",
])
def test_vert_le_remede_joue_passe(tmp_path: Path, ligne: str) -> None:
    _ecrire(tmp_path, "tests/budget.test.mjs", ligne + "\n" + CONSOMME)
    sortie = rejeu.analyser(tmp_path)
    assert sortie.verdict == "PASS" and sortie.findings == []
    assert sortie.surface["etats_bornes"][0]["regle"] == ""


@pytest.mark.parametrize("ligne", ["// Rejeu : plus tard", "// Rejeu : période 24"])
def test_rouge_une_declaration_qui_ne_dit_rien_est_refusee(tmp_path: Path, ligne: str) -> None:
    """RJ2 : la ligne existe, elle ne dit ni « état créé » ni une période chiffrée."""
    _ecrire(tmp_path, "tests/budget.test.mjs", ligne + "\n" + CONSOMME)
    sortie = rejeu.analyser(tmp_path)
    (constat,) = [f for f in sortie.findings if f.id.startswith("rejeu:")]
    assert sortie.verdict == "FAIL" and "RJ2" in constat.message and "ne dit ni" in constat.message


def test_une_recette_sans_etat_borne_est_sans_objet_et_le_prouve(tmp_path: Path) -> None:
    _ecrire(tmp_path, "tests/simple.test.mjs", "assert.equal(1 + 1, 2);\n")
    _ecrire(tmp_path, "tests/prix.test.mjs", "assert.equal(prix, 1429); assert.equal(t, '4,29');\n")
    sortie = rejeu.analyser(tmp_path)
    assert sortie.verdict == "NA" and "aucun ne nomme d état borné" in sortie.non_juge[-1]


def test_le_code_du_produit_n_est_pas_une_recette(tmp_path: Path) -> None:
    _ecrire(tmp_path, "src/app.js", CONSOMME)
    sortie = rejeu.analyser(tmp_path)
    assert sortie.verdict == "NA" and "aucun fichier de recette" in sortie.non_juge[-1]


def test_un_dossier_ignore_par_git_ou_hors_perimetre_n_est_pas_lu(tmp_path: Path) -> None:
    _ecrire(tmp_path, "node_modules/x/budget.test.mjs", CONSOMME)
    _ecrire(tmp_path, ".venv/lib/test_budget.py", CONSOMME)
    assert rejeu.recettes(tmp_path) == []


def test_un_document_de_commandes_est_juge_comme_une_recette(tmp_path: Path) -> None:
    _ecrire(
        tmp_path, "COMMANDES.md",
        "## Tester\n\nLa recette consomme le quota de 100 requêtes par jour.\n",
    )
    assert rejeu.analyser(tmp_path).verdict == "FAIL"


# --- 2. Le cas rouge du second passage, joué pour de bon ----------------------------------------
# La recette : 60 jetons consommés à chaque passage sur un budget de 100, dans une base-fichier.
RECETTE = '''\
{declaration}
"""Recette : consomme {nom_etat} d un client dans la base de recette."""
import json
import os
import sys
import uuid
from pathlib import Path

base = Path(os.environ["BASE_DE_RECETTE"])
etat = json.loads(base.read_text(encoding="utf-8")) if base.exists() else {{}}
client = {client}
reste = etat.get(client, 100)
if reste < 60:
    print("{refus} : le client", client, "n a plus que", reste)
    sys.exit(1)
etat[client] = reste - 60
base.write_text(json.dumps(etat), encoding="utf-8")
print("recette verte, reste", etat[client])
'''
PERSISTANT = '"client-de-recette"'
NEUF = 'f"client-{uuid.uuid4()}"'


def _produit(
    racine: Path, monkeypatch, *, declaration: str = "", client: str = PERSISTANT,
    vocabulaire: bool = True, base_initiale: dict | None = None,
) -> Path:
    """Un produit dont la recette `recette_budget.py` consomme un budget persistant."""
    _ecrire(racine, "recette_budget.py", RECETTE.format(
        declaration=declaration, client=client,
        nom_etat="le budget" if vocabulaire else "des jetons",
        refus="429 budget_exceeded" if vocabulaire else "refus",
    ))
    base = racine.parent / f"{racine.name}-base.json"
    if base_initiale is not None:
        base.write_text(json.dumps(base_initiale), encoding="utf-8")
    monkeypatch.setenv("BASE_DE_RECETTE", str(base))
    monkeypatch.setenv(rejeu.VARIABLE, f'"{sys.executable}" recette_budget.py')
    return racine


def _constats(sortie) -> dict[str, object]:
    return {f.id: f for f in sortie.findings}


def test_rouge_une_recette_qui_consomme_un_budget_persistant_rend_fail_au_second_passage(
    tmp_path: Path, monkeypatch
) -> None:
    """Le cas du lot. Passage 1 vert (100 -> 40), passage 2 rouge (40 < 60) : FAIL qui le dit."""
    produit = _produit(tmp_path / "p", monkeypatch)
    sortie = rejeu.analyser(produit)
    assert sortie.verdict == "FAIL"
    second = _constats(sortie)[rejeu.ID_SECOND_PASSAGE]
    assert second.classe == classes.RECETTE_NON_REJOUABLE
    assert "VERTE au premier passage (code 0)" in second.message
    assert "ROUGE au second sur la même base (code 1)" in second.message
    assert "429 budget_exceeded" in second.message
    assert sortie.surface["second_passage"]["codes"] == [0, 1]


def test_vert_la_meme_recette_qui_cree_son_etat_a_chaque_passage_se_rejoue(
    tmp_path: Path, monkeypatch
) -> None:
    produit = _produit(
        tmp_path / "p", monkeypatch, client=NEUF, declaration="# Rejeu : état créé à chaque passage"
    )
    sortie = rejeu.analyser(produit)
    assert sortie.verdict == "PASS" and sortie.findings == []
    assert sortie.surface["second_passage"] == {
        "commande": f'"{sys.executable}" recette_budget.py', "statut": "rejouable", "codes": [0, 0]
    }
    assert rejeu.ID_SECOND_PASSAGE in sortie.surface["elements_exerces"]


def test_vert_la_meme_recette_qui_declare_sa_periode_n_est_pas_jugee_au_second_passage(
    tmp_path: Path, monkeypatch
) -> None:
    """Le second passage est rouge, la période déclarée le dispense : PASS, et le rapport le dit."""
    produit = _produit(tmp_path / "p", monkeypatch, declaration="# Rejeu : période 24 h")
    sortie = rejeu.analyser(produit)
    assert sortie.verdict == "PASS" and sortie.findings == []
    ligne = next(ligne for ligne in sortie.non_juge if "second passage ROUGE" in ligne)
    assert "déclarent une période de rejeu" in ligne and "n est pas jugé" in ligne
    assert rejeu.ID_SECOND_PASSAGE not in sortie.surface["elements_exerces"]
    assert rejeu.ID_SECOND_PASSAGE not in sortie.surface["elements_non_exerces"]


def test_rouge_une_declaration_d_etat_cree_contredite_par_le_second_passage(
    tmp_path: Path, monkeypatch
) -> None:
    """La déclaration se prouve par un second passage : ici elle est fausse (client persistant)."""
    produit = _produit(
        tmp_path / "p", monkeypatch, declaration="# Rejeu : état créé à chaque passage"
    )
    sortie = rejeu.analyser(produit)
    assert sortie.verdict == "FAIL"
    second = _constats(sortie)[rejeu.ID_SECOND_PASSAGE]
    assert "CONTREDITE" in second.message and "recette_budget.py" in second.message


def test_rouge_sans_le_vocabulaire_de_la_convention_le_second_passage_accuse_quand_meme(
    tmp_path: Path, monkeypatch
) -> None:
    """Ce que la lecture ne voit pas (limite déclarée du pilot) : le rejeu le voit."""
    produit = _produit(tmp_path / "p", monkeypatch, vocabulaire=False)
    assert rejeu.declarations(produit) == []
    sortie = rejeu.analyser(produit)
    assert sortie.verdict == "FAIL"
    second = _constats(sortie)[rejeu.ID_SECOND_PASSAGE]
    assert "aucun fichier de recette ne nomme d état borné" in second.message


def test_une_recette_rouge_des_le_premier_passage_n_est_pas_un_cas_de_rejeu(
    tmp_path: Path, monkeypatch
) -> None:
    produit = _produit(tmp_path / "p", monkeypatch, base_initiale={"client-de-recette": 10})
    sortie = rejeu.analyser(produit)
    assert sortie.verdict == "FAIL"
    second = _constats(sortie)[rejeu.ID_SECOND_PASSAGE]
    assert second.classe == classes.SUITE_ROUGE
    assert "ROUGE dès son premier passage" in second.message
    assert sortie.surface["second_passage"]["codes"] == [1]


def test_sans_commande_declaree_seule_la_declaration_est_lue_et_le_rapport_le_dit(
    tmp_path: Path, monkeypatch
) -> None:
    produit = _produit(tmp_path / "p", monkeypatch, declaration="# Rejeu : période 24 h")
    monkeypatch.delenv(rejeu.VARIABLE)
    sortie = rejeu.analyser(produit)
    assert sortie.verdict == "PASS" and sortie.surface["second_passage"] is None
    assert any("second passage NON joué" in ligne for ligne in sortie.non_juge)
    # la base n'a pas été touchée : le pan n'a rien joué
    assert not (tmp_path / "p-base.json").exists()


def test_une_commande_illisible_est_nommee_et_le_second_passage_jamais_compte_joue(
    tmp_path: Path, monkeypatch
) -> None:
    produit = _produit(tmp_path / "p", monkeypatch, declaration="# Rejeu : période 24 h")
    monkeypatch.setenv(rejeu.VARIABLE, 'python "recette_budget.py')
    sortie = rejeu.analyser(produit)
    assert sortie.verdict == "FAIL"
    second = _constats(sortie)[rejeu.ID_SECOND_PASSAGE]
    assert "jamais joué" in second.message and rejeu.VARIABLE in second.message


def test_un_delai_depasse_rend_delai_depasse(tmp_path: Path, monkeypatch) -> None:
    _ecrire(tmp_path / "p", "dort.py", "import time\ntime.sleep(30)\n")
    _ecrire(tmp_path / "p", "recette_x.py", "# budget\n")
    monkeypatch.setenv(rejeu.VARIABLE, f'"{sys.executable}" dort.py')
    monkeypatch.setenv(rejeu.ENV_DELAI, "1")
    sortie = rejeu.analyser(tmp_path / "p")
    assert sortie.verdict == "DELAI_DEPASSE" and rejeu.ENV_DELAI in sortie.non_juge[-1]


def test_la_commande_est_jouee_deux_fois_et_pas_trois(tmp_path: Path, monkeypatch) -> None:
    produit = _produit(
        tmp_path / "p", monkeypatch, client=NEUF, declaration="# Rejeu : état créé à chaque passage"
    )
    rejeu.analyser(produit)
    rejeu.analyser(produit)  # mémorisé : un audit ne rejoue pas la recette à chaque lecture
    base = json.loads((tmp_path / "p-base.json").read_text(encoding="utf-8"))
    assert len(base) == 2, "deux passages, deux clients neufs : la commande n'a tourné que 2 fois"


def test_le_rejeu_n_ecrit_rien_dans_le_produit(tmp_path: Path, monkeypatch) -> None:
    produit = _produit(
        tmp_path / "p", monkeypatch, client=NEUF, declaration="# Rejeu : état créé à chaque passage"
    )
    avant = sorted(p.name for p in produit.iterdir())
    rejeu.analyser(produit)
    assert sorted(p.name for p in produit.iterdir()) == avant

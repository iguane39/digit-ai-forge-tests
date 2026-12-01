"""TF-2972, TF-2973, TF-2975 — une campagne de mutation se termine, ou se declare, sans planter.

Les faits (constates le 30/11/2026 sur des produits reels) :

  - TF-2972 : une campagne `FORGE_TESTS_MUTATION=1` coupee de l'exterieur apres 50 minutes a laisse
    `backend/app/attendus.py` mute (`"@" in` devenu `"@" not in`) ; la campagne suivante a rendu la
    suite rouge sans jouer un mutant. Recidive de TF-2091 et TF-2126.
  - TF-2973 : `timeout=600` en dur sur la suite de reference.
  - TF-2975 : sur `TimeoutExpired`, le bilan lisait `carte_tests` (defini seulement apres la
    suite de reference) -> `UnboundLocalError`, et `forge/mutation-derniere-campagne.json` etait
    reecrit a « 0 mutant viable, score 0,0 ».

Les doubles remplacent l'EXECUTION de la suite du projet (jamais lancee ici) ; tout le reste du
parcours de `analyser` est reel : decouverte, mutants, pose, restauration octet pour octet, verrou,
bilan, verdict. Chaque test porte son sens ROUGE : ce qui casse si la regle se defait.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from forge_tests.adaptateurs import mutation

_VERROU = mutation.VERROU_MUTATION
_SOURCE = "def signe(x):\n    if x > 0:\n        return 1\n    return 0\n"


def _projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Un projet minuscule : un module, un interpreteur factice, la porte de D-34 ouverte."""
    projet = tmp_path / "produit"
    app = projet / "app"
    app.mkdir(parents=True)
    (app / "__init__.py").write_text("", encoding="utf-8")
    (app / "calcul.py").write_bytes(_SOURCE.encode("utf-8"))
    venv = projet / ".venv" / "Scripts"
    venv.mkdir(parents=True)
    (venv / "python.exe").write_text("", encoding="utf-8")
    (projet / "forge").mkdir()

    monkeypatch.setenv("FORGE_TESTS_MUTATION", "1")
    monkeypatch.delenv("FORGE_TESTS_MUTATION_CIBLAGE", raising=False)
    monkeypatch.delenv(mutation.ENV_DELAI_MUTATION, raising=False)
    monkeypatch.setattr(mutation, "racine_execution", lambda _c: projet)
    monkeypatch.setattr(mutation, "paquet_sources", lambda _c: app)
    monkeypatch.setattr(mutation, "resume_fichiers", lambda _c: {})
    monkeypatch.setattr(mutation, "_suite_verte_ou_injouable", lambda _r, _p: True)
    return projet


def _expire(*_a: object, **_k: object) -> bool:
    raise subprocess.TimeoutExpired(cmd="pytest", timeout=1)


def _bilan(projet: Path) -> Path:
    return projet / "forge" / "mutation-derniere-campagne.json"


def _poser_bilan_complet(projet: Path) -> str:
    """Le dernier bilan d'une campagne TERMINEE : ce qu'une campagne coupee ne doit pas ecraser."""
    texte = json.dumps({"sha": "abc1234", "mutants_viables": 9, "tues": 8, "score": 0.8889})
    _bilan(projet).write_text(texte, encoding="utf-8")
    return texte


# --- TF-2975 : la suite de reference qui depasse son delai ---------------------------------------
@pytest.mark.parametrize("ciblage", [False, True], ids=["pleine", "CIBLAGE=1"])
def test_une_suite_de_reference_hors_delai_declare_le_pan_au_lieu_de_planter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ciblage: bool
) -> None:
    """ROUGE avant : `UnboundLocalError: carte_tests` au bilan — avec ET sans CIBLAGE=1 (le
    drapeau n'y change rien, la variable n'etait definie qu'apres la suite de reference)."""
    projet = _projet(tmp_path, monkeypatch)
    monkeypatch.setattr(mutation, "_ciblage_demande", lambda: ciblage)
    monkeypatch.setattr(mutation, "_suite_verte_ou_injouable", _expire)
    avant = _poser_bilan_complet(projet)

    sortie = mutation.analyser(projet)

    assert sortie.verdict == "DELAI_DEPASSE"
    motif = sortie.non_juge[-1]
    assert mutation.ENV_DELAI_MUTATION in motif, "le motif nomme le reglage qui leve le delai"
    assert "aucune source n a ete alteree" in motif
    assert sortie.mutation is None, "aucun score n'est publie pour une campagne qui n'a rien joue"
    assert _bilan(projet).read_text(encoding="utf-8") == avant, "le dernier bilan reste intact"
    assert (projet / "app" / "calcul.py").read_bytes() == _SOURCE.encode("utf-8")
    assert not (projet / _VERROU).exists()


# --- TF-2975 : le bilan ne s'ecrit qu'apres une campagne terminee --------------------------------
def test_un_mutant_dont_le_rejeu_expire_n_est_pas_compte_et_le_bilan_n_est_pas_ecrit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ROUGE avant : le mutant en cours etait deja compte viable, donc « tue » par defaut, et le
    bilan partiel etait ecrit comme une campagne terminee."""
    projet = _projet(tmp_path, monkeypatch)
    avant = _poser_bilan_complet(projet)
    appels: list[int] = []

    def _suite(_racine: Path, _python: Path, _selection: object, _delai: object = None) -> bool:
        appels.append(1)
        if len(appels) == 2:
            raise subprocess.TimeoutExpired(cmd="pytest", timeout=1)
        return False  # le premier mutant est tue

    monkeypatch.setattr(mutation, "_suite_verte", _suite)

    sortie = mutation.analyser(projet)

    assert len(appels) == 2
    assert sortie.mutation["mutants_viables"] == 1, "seul le mutant JUGE compte"
    assert sortie.mutation["a_la_demande"]["notee"] is False
    assert any("DELAI_DEPASSE" in m for m in sortie.non_juge)
    assert _bilan(projet).read_text(encoding="utf-8") == avant
    assert (projet / "app" / "calcul.py").read_bytes() == _SOURCE.encode("utf-8"), "G-1"
    assert not (projet / _VERROU).exists()


def test_une_campagne_coupee_avant_son_premier_verdict_n_ecrit_ni_score_ni_bilan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ROUGE avant : un score (1,0 ou 0,0) et un bilan « notee » pour zero mutant juge."""
    projet = _projet(tmp_path, monkeypatch)
    monkeypatch.setattr(mutation, "_suite_verte", _expire)

    sortie = mutation.analyser(projet)

    assert sortie.verdict == "DELAI_DEPASSE"
    assert sortie.mutation is None
    assert not _bilan(projet).exists(), "aucune campagne terminee : aucun bilan"
    assert (projet / "app" / "calcul.py").read_bytes() == _SOURCE.encode("utf-8")


def test_une_campagne_terminee_ecrit_son_bilan_avec_sa_duree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sens VERT : le correctif ne prive pas une campagne qui va a son terme de son bilan."""
    projet = _projet(tmp_path, monkeypatch)
    monkeypatch.setattr(mutation, "_suite_verte", lambda *_a, **_k: False)

    sortie = mutation.analyser(projet)

    assert sortie.verdict in {"PASS", "FAIL"}
    assert sortie.mutation["a_la_demande"]["notee"] is True
    bilan = json.loads(_bilan(projet).read_text(encoding="utf-8"))
    assert bilan["mutants_viables"] == sortie.mutation["mutants_viables"] > 0
    assert isinstance(bilan["duree_pan_s"], (int, float)), "la duree alimente la proposition"


def test_le_ciblage_actif_passe_la_suite_de_reference_et_publie_sa_carte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CIBLAGE=1 couvert de bout en bout : carte obtenue, mutants cibles comptes, aucun plantage."""
    projet = _projet(tmp_path, monkeypatch)
    monkeypatch.setattr(mutation, "_ciblage_demande", lambda: True)
    carte = {"app/calcul.py": {n: ["tests/t.py::test_a"] for n in range(1, 6)}}
    monkeypatch.setattr(mutation, "_carte_tests", lambda *_a: carte)
    vus: list[object] = []

    def _suite(_r: Path, _p: Path, selection: object, _d: object = None) -> bool:
        vus.append(selection)
        return False

    monkeypatch.setattr(mutation, "_suite_verte", _suite)

    sortie = mutation.analyser(projet)

    ciblage = sortie.mutation["ciblage"]
    assert ciblage["actif"] is True and ciblage["carte_obtenue"] is True
    assert ciblage["mutants_cibles"] == len(vus) > 0
    assert all(v == ["tests/t.py::test_a"] for v in vus)


def test_le_ciblage_actif_sans_carte_repart_en_suite_entiere_sans_planter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    projet = _projet(tmp_path, monkeypatch)
    monkeypatch.setattr(mutation, "_ciblage_demande", lambda: True)
    monkeypatch.setattr(mutation, "_carte_tests", lambda *_a: None)
    monkeypatch.setattr(mutation, "_suite_verte", lambda *_a, **_k: False)

    sortie = mutation.analyser(projet)

    assert sortie.mutation["ciblage"]["carte_obtenue"] is False
    assert sortie.mutation["ciblage"]["mutants_cibles"] == 0


# --- TF-2973 : le delai se regle, et se derive de la duree mesuree --------------------------------
def test_le_delai_d_un_mutant_derive_de_la_duree_mesuree_de_la_suite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ROUGE avant : 600 s pour tout le monde, une suite de 40 minutes expirait des le premier
    mutant."""
    monkeypatch.delenv(mutation.ENV_DELAI_MUTATION, raising=False)
    assert mutation.delai_mutant(2400.0) == 3 * 2400
    assert mutation.delai_mutant(10.0) == mutation.DELAI_MUTATION_PLANCHER_S, "jamais sous 600 s"


def test_le_delai_se_regle_par_le_projet_et_une_valeur_illisible_n_est_pas_devinee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(mutation.ENV_DELAI_MUTATION, "5400")
    assert mutation.delai_suite_reference() == 5400
    assert mutation.delai_mutant(10.0) == 5400
    for illisible in ("abc", "-3", "0", ""):
        monkeypatch.setenv(mutation.ENV_DELAI_MUTATION, illisible)
        assert mutation.delai_mutant(10.0) == mutation.DELAI_MUTATION_PLANCHER_S


def test_le_delai_de_reference_suit_celui_de_la_suite_backend_quand_il_est_plus_long(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La meme suite vient de tourner sous coverage dans le delai backend : la rejouer sans
    coverage dans un delai plus court serait incoherent."""
    monkeypatch.delenv(mutation.ENV_DELAI_MUTATION, raising=False)
    monkeypatch.setattr(mutation, "delai_backend", lambda: (1500, "delai regle par le projet"))
    assert mutation.delai_suite_reference() == 1500
    monkeypatch.setattr(mutation, "delai_backend", lambda: (300, "delai par defaut"))
    assert mutation.delai_suite_reference() == mutation.DELAI_MUTATION_PLANCHER_S


def test_le_delai_est_bien_ce_que_subprocess_recoit(monkeypatch: pytest.MonkeyPatch) -> None:
    vus: list[object] = []

    class _Fini:
        returncode = 0

    def _faux_run(_argv: object, **kw: object) -> _Fini:
        vus.append(kw["timeout"])
        return _Fini()

    monkeypatch.setattr(mutation.subprocess, "run", _faux_run)
    monkeypatch.setattr(mutation, "_purger_bytecode", lambda _r: None)
    monkeypatch.delenv(mutation.ENV_DELAI_MUTATION, raising=False)
    monkeypatch.setattr(mutation, "delai_backend", lambda: (900, ""))

    mutation._suite_verte(Path("."), Path("python"))
    mutation._suite_verte(Path("."), Path("python"), None, 4321)

    assert vus == [900, 4321]


# --- TF-2972 : la duree se dit avant le lancement -------------------------------------------------
def test_la_duree_estimee_est_annoncee_avant_la_premiere_alteration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """ROUGE avant : aucune annonce, la campagne se taisait jusqu'a son premier avancement."""
    projet = _projet(tmp_path, monkeypatch)
    annonces_vues: list[str] = []

    def _suite(racine: Path, _p: Path, _s: object, _d: object = None) -> bool:
        annonces_vues.append(capsys.readouterr().err)  # ce qui est deja sorti AVANT ce rejeu
        return False

    monkeypatch.setattr(mutation, "_suite_verte", _suite)

    sortie = mutation.analyser(projet)

    premiere = annonces_vues[0]
    assert "duree estimee au plus" in premiere
    assert f"{sortie.mutation['estimation']['mutants_prevus']} mutant(s) a jouer" in premiere
    assert sortie.mutation["estimation"]["delai_par_mutant_s"] >= 600


def test_la_proposition_de_campagne_dit_la_duree_de_la_derniere_campagne(
    tmp_path: Path,
) -> None:
    """Avant le lancement : la porte D-34 propose la campagne ET dit ce qu'elle a coute."""
    projet = tmp_path
    (projet / "app").mkdir()
    (projet / "forge").mkdir()
    sans = mutation._etat_peremption(projet, projet, projet / "app")["proposition"]
    assert "Duree inconnue" in sans
    _bilan(projet).write_text(
        json.dumps({"sha": "0" * 40, "mutants_viables": 115, "duree_pan_s": 4020.0}),
        encoding="utf-8",
    )
    avec = mutation._etat_peremption(projet, projet, projet / "app")["proposition"]
    assert "115 mutants" in avec and "67 min" in avec


# --- TF-2972 : restaurer l'arbre sur tout arret ---------------------------------------------------
def test_un_sigterm_pendant_la_fenetre_restaure_les_sources_et_retire_le_verrou(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ROUGE avant : le SIGTERM tuait le processus sans `finally` — mutant fige, verrou reste."""
    projet = _projet(tmp_path, monkeypatch)
    monkeypatch.setattr(
        mutation, "_suite_verte", lambda *_a, **_k: signal.raise_signal(signal.SIGTERM)
    )
    ancien = signal.getsignal(signal.SIGTERM)

    with pytest.raises(SystemExit) as sortie:
        mutation.analyser(projet)

    assert sortie.value.code == 128 + int(signal.SIGTERM)
    assert (projet / "app" / "calcul.py").read_bytes() == _SOURCE.encode("utf-8"), "G-1"
    assert not (projet / _VERROU).exists()
    assert signal.getsignal(signal.SIGTERM) == ancien, "le gestionnaire d'origine est remis"


def test_la_garde_de_signaux_installe_puis_remet_les_gestionnaires() -> None:
    ancien = signal.getsignal(signal.SIGTERM)
    with mutation.arret_propre() as installes:
        assert signal.SIGTERM in installes
        assert signal.getsignal(signal.SIGTERM) is not ancien
    assert signal.getsignal(signal.SIGTERM) == ancien


# --- TF-2972 : un arbre laisse mute se constate a l'ouverture de la campagne suivante -------------
def _pid_mort() -> int:
    enfant = subprocess.Popen([sys.executable, "-c", "pass"])
    enfant.wait()
    return enfant.pid


def _laisser_une_campagne_coupee(projet: Path, *, mutee: bool, pid: int) -> Path:
    """Reproduit l'etat laisse par un arret dur : le verrou pose, et le fichier mute ou non."""
    fichier = projet / "app" / "calcul.py"
    octets = {fichier: fichier.read_bytes()}
    verrou = mutation._poser_verrou_mutation(projet, [fichier], octets)
    assert verrou is not None
    charge = json.loads(verrou.read_text(encoding="utf-8"))
    charge["pid"] = pid
    verrou.write_text(json.dumps(charge), encoding="utf-8")
    if mutee:
        fichier.write_bytes(_SOURCE.replace("x > 0", "x < 0").encode("utf-8"))
    return fichier


def test_le_verrou_porte_l_empreinte_de_chaque_original(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    fichier = tmp_path / "app" / "calcul.py"
    fichier.write_bytes(b"x = 1\n")
    verrou = mutation._poser_verrou_mutation(tmp_path, [fichier], {fichier: b"x = 1\n"})
    charge = json.loads(verrou.read_text(encoding="utf-8"))
    assert charge["empreintes"] == {"app/calcul.py": mutation._empreinte_octets(b"x = 1\n")}


def test_une_campagne_coupee_laissant_un_arbre_mute_refuse_la_suivante(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ROUGE avant : la campagne suivante prenait le mutant pour l'original (« originaux » lus sur
    l'arbre mute) puis le figeait a la restauration, ou rendait « suite rouge » sans le dire."""
    projet = _projet(tmp_path, monkeypatch)
    fichier = _laisser_une_campagne_coupee(projet, mutee=True, pid=_pid_mort())
    mute = fichier.read_bytes()
    jouees: list[int] = []
    monkeypatch.setattr(mutation, "_suite_verte", lambda *_a, **_k: jouees.append(1) or False)

    sortie = mutation.analyser(projet)

    assert sortie.verdict == "SKIP"
    motif = sortie.non_juge[-1]
    assert "ARBRE MUTE" in motif and "app/calcul.py" in motif
    assert "git checkout" in motif, "le remede est dit"
    assert jouees == [], "aucun mutant joue sur un arbre deja mute"
    assert fichier.read_bytes() == mute, "la campagne ne touche pas a l'arbre qu'elle refuse"
    assert (projet / _VERROU).exists(), "le verrou reste : il dit l'etat de l'arbre"


def test_un_audit_sans_mutation_signale_aussi_l_arbre_laisse_mute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    projet = _projet(tmp_path, monkeypatch)
    monkeypatch.delenv("FORGE_TESTS_MUTATION", raising=False)
    _laisser_une_campagne_coupee(projet, mutee=True, pid=_pid_mort())

    sortie = mutation.analyser(projet)

    assert sortie.verdict == "SKIP"
    assert any("ARBRE MUTE" in m for m in sortie.non_juge)


def test_un_verrou_perime_dont_l_arbre_est_intact_est_retire_et_la_campagne_continue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sens VERT : un reste inoffensif (arret entre deux mutants, deja restaure) ne bloque rien."""
    projet = _projet(tmp_path, monkeypatch)
    _laisser_une_campagne_coupee(projet, mutee=False, pid=_pid_mort())
    monkeypatch.setattr(mutation, "_suite_verte", lambda *_a, **_k: False)

    sortie = mutation.analyser(projet)

    assert sortie.verdict in {"PASS", "FAIL"}
    assert any("perime" in m and "arbre intact" in m for m in sortie.non_juge)
    assert not (projet / _VERROU).exists()


def test_une_campagne_vivante_sur_le_meme_arbre_refuse_la_seconde(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deux campagnes sur le meme arbre figent un mutant (TF-2091) : la seconde ne s'ouvre pas.
    Le processus parent de la recette est vivant, et n'est pas le nôtre."""
    projet = _projet(tmp_path, monkeypatch)
    _laisser_une_campagne_coupee(projet, mutee=False, pid=os.getppid())
    monkeypatch.setattr(mutation, "_suite_verte", lambda *_a, **_k: False)

    sortie = mutation.analyser(projet)

    assert sortie.verdict == "SKIP"
    assert "EN COURS" in sortie.non_juge[-1]


def test_un_verrou_sans_empreintes_dit_l_etat_inconnu_au_lieu_de_le_deviner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    projet = _projet(tmp_path, monkeypatch)
    (projet / _VERROU).write_text(
        json.dumps({"pid": _pid_mort(), "fichiers": ["app/calcul.py"]}), encoding="utf-8"
    )
    monkeypatch.setattr(mutation, "_suite_verte", lambda *_a, **_k: False)

    sortie = mutation.analyser(projet)

    assert sortie.verdict == "SKIP"
    assert "INCONNU" in sortie.non_juge[-1]


def test_sonder_un_processus_n_envoie_aucun_signal() -> None:
    """Sous Windows `os.kill(pid, 0)` enverrait CTRL_C_EVENT : la sonde passe par l'API systeme."""
    assert mutation._processus_vivant(os.getpid()) is True
    assert mutation._processus_vivant(_pid_mort()) is False
    assert mutation._processus_vivant(0) is False

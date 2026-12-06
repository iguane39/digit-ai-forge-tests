"""TF-3104 — la recette juge la PÉREMPTION des préalables, et `.venv` se juge face à `uv.lock`.

Fait mesuré le 06/12/2026 : `preparer_arbre.py` sait refaire un build ou des dépendances plus
anciens que leurs sources (`a_preparer`, `perime`), mais `verifier_corpus.py` ne jugeait que
l'ABSENCE des préalables (`prerequis_absents`) : un `dist` du 12/08 lançait encore la recette
entière sans un mot, et servait 3 refus V30 faux. Et `backend/.venv` d'un banc n'était jugé face à
aucun verrou.

Deux sens prouvés, sur un banc jetable en dossier temporaire (dépôt git réel, fichiers datés par
`os.utime`) :

  ITEM 1 — la recette
  - ROUGE  — un préalable périmé : la recette s'arrête AVANT tout banc (`analyser_servi` n'est pas
             appelé), rend 3 comme un préalable absent, et nomme le produit, ses deux dates et la
             commande de remède ;
  - VERT   — arbre à jour : la recette passe la porte et atteint le banc ; le REMÈDE (la
             préparation elle-même) lève l'arrêt ;
  - CONTRE-ÉPREUVES — une sélection sans banc n'est pas arrêtée ; un préalable seulement absent
             garde son comportement (la recette va au banc et dit « non mesuré »).

  ITEM 2 — `.venv` face à `uv.lock`
  - ROUGE  — `uv.lock` plus récent que `.venv` : la préparation rejoue `uv sync` de CE banc
             seulement et dit pourquoi avec les deux dates ; `--verifier` rend 3 sans rien jouer ;
  - VERT   — `.venv` plus frais que le verrou : rien n'est rejoué ;
  - CONTRE-ÉPREUVES — un `uv sync` qui ne change rien (cas réel) ne laisse pas `.venv` périmé pour
             toujours ; une installation récente dans `site-packages` compte comme synchronisation ;
             sans `uv.lock`, jamais périmé.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from recette import preparer_arbre as pa
from recette import verifier_corpus as vc

T0 = time.time() - 100_000  # l'état de départ : tout est daté d'il y a plus d'un jour
HIER = T0 + 50_000
RECENT = T0 + 90_000


class _BancAtteint(Exception):
    """La recette a passé la porte des préalables et lancé l'audit d'un banc."""


def _dater(chemin: Path, horodatage: float) -> None:
    cibles = [chemin, *chemin.rglob("*")] if chemin.is_dir() else [chemin]
    for cible in cibles:
        os.utime(cible, (horodatage, horodatage))


def _banc_jetable(racine: Path) -> Path:
    """Les deux bancs prêts, tout daté de T0, sous un dépôt git."""
    for banc in pa.BANCS:
        base = racine / "fixtures" / banc
        back, front = base / "backend", base / "frontend"
        (back / ".venv" / "Lib" / "site-packages").mkdir(parents=True)
        (back / ".venv" / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
        (back / "uv.lock").write_text("version = 1\n", encoding="utf-8")
        (front / "src").mkdir(parents=True)
        (front / "index.html").write_text("<html></html>", encoding="utf-8")
        (front / "src" / "main.jsx").write_text("export {};\n", encoding="utf-8")
        (front / "package-lock.json").write_text("{}", encoding="utf-8")
        (front / "node_modules" / "paquet").mkdir(parents=True)
        (front / "node_modules" / "paquet" / "index.js").write_text("1", encoding="utf-8")
        (front / "dist").mkdir()
        (front / "dist" / "index.html").write_text("<html>build</html>", encoding="utf-8")
    _dater(racine, T0)
    environnement = {cle: val for cle, val in os.environ.items() if not cle.startswith("GIT_")}
    for argv in (("init", "-q"), ("add", "-A")):
        subprocess.run(["git", "-C", str(racine), *argv], check=True, capture_output=True,
                       env=environnement)
    return racine


def _front(racine: Path, banc: str = "banc-vert") -> Path:
    return racine / "fixtures" / banc / "frontend"


def _back(racine: Path, banc: str = "banc-vert") -> Path:
    return racine / "fixtures" / banc / "backend"


def _poser(fichier: Path, horodatage: float) -> None:
    os.utime(fichier, (horodatage, horodatage))


class _Executeur:
    """Joue les étapes comme l'outil. `uv_ne_change_rien` : `uv sync` sur un environnement déjà
    conforme n'écrit rien (cas réel mesuré le 06/12/2026) ; `npm run build` réécrit `dist`."""

    def __init__(self, *, uv_ne_change_rien: bool = True) -> None:
        self.appels: list[tuple[tuple[str, ...], Path]] = []
        self.uv_ne_change_rien = uv_ne_change_rien

    def __call__(self, argv: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        cwd = Path(str(options["cwd"]))
        commande = tuple(argv[1:])
        self.appels.append((commande, cwd))
        maintenant = time.time()
        if commande == ("run", "build"):
            (cwd / "dist" / "index.html").write_text("<html>neuf</html>", encoding="utf-8")
            _dater(cwd / "dist", maintenant)
        elif commande == ("ci", "--offline"):
            _dater(cwd / "node_modules", maintenant)
        elif commande[:1] == ("sync",) and not self.uv_ne_change_rien:
            _dater(cwd / ".venv", maintenant)
        return subprocess.CompletedProcess(argv, 0, "ok", "")


def _chercher(nom: str) -> str:
    return f"/outils/{nom}"


def _appels(executeur: _Executeur, racine: Path) -> list[tuple[str, ...]]:
    return [(cwd.relative_to(racine).parts[1], *commande) for commande, cwd in executeur.appels]


@pytest.fixture
def recette(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """`vc.main` sur le banc jetable : l'audit d'un banc LÈVE `_BancAtteint`, rien d'autre."""
    racine = _banc_jetable(tmp_path)
    monkeypatch.setattr(vc, "RACINE", racine)
    monkeypatch.setattr(vc, "ROUGE", racine / "fixtures" / "banc-rouge")
    monkeypatch.setattr(vc, "VERT", racine / "fixtures" / "banc-vert")
    monkeypatch.setattr(vc, "empreinte_arbre", lambda *_a, **_k: None)

    def _banc(_banc_path: Path) -> dict:
        raise _BancAtteint

    monkeypatch.setattr(vc, "analyser_servi", _banc)
    monkeypatch.setattr(vc, "_empreintes", lambda *_a, **_k: {})
    return racine


# --- ITEM 1 : la recette arrête un préalable périmé -----------------------------------------------
def test_rouge_un_dist_perime_arrete_la_recette_avant_tout_banc_code_3(
    recette: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _poser(_front(recette) / "index.html", HIER)  # la source change APRÈS le build (T0)

    code = vc.main(["--section", "dashboard"])  # un `_BancAtteint` levé ferait échouer le test

    sortie = capsys.readouterr().out
    assert code == 3, "même code qu'un préalable absent (verdict_s01)"
    assert "PRÉREQUIS PÉRIMÉ" in sortie and "banc-vert : build du front" in sortie
    assert "dist" in sortie and "index.html" in sortie, "le produit et la source se nomment"
    assert pa._jour(T0) in sortie and pa._jour(HIER) in sortie, "les deux dates se disent"
    assert pa.COMMANDE in sortie, "la commande de remède se lit"
    assert "RECETTE ARRÊTÉE avant tout banc" in sortie and "S-01 NON PRONONCÉ" in sortie


def test_rouge_un_venv_perime_arrete_aussi_la_recette(
    recette: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _poser(_back(recette, "banc-rouge") / "uv.lock", HIER)

    assert vc.main(["--section", "dashboard"]) == 3

    sortie = capsys.readouterr().out
    assert "banc-rouge : environnement Python des essais" in sortie
    assert ".venv" in sortie and "uv.lock" in sortie
    assert pa._jour(T0) in sortie and pa._jour(HIER) in sortie and pa.COMMANDE in sortie


def test_vert_un_arbre_a_jour_passe_la_porte_et_atteint_le_banc(recette: Path) -> None:
    with pytest.raises(_BancAtteint):
        vc.main(["--section", "dashboard"])


def test_vert_le_remede_leve_l_arret(recette: Path) -> None:
    """Jouer le remède que le message recommande : la préparation, puis la porte s'ouvre."""
    _poser(_front(recette) / "index.html", HIER)
    _poser(_back(recette) / "uv.lock", HIER)
    assert vc.main(["--section", "dashboard"]) == 3

    assert pa.preparer(recette, _Executeur(), _chercher) == 0

    with pytest.raises(_BancAtteint):
        vc.main(["--section", "dashboard"])


def test_contre_epreuve_une_selection_sans_banc_n_est_pas_arretee(
    recette: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`unitaire`, `lint`, `dette` jugent des pièces, pas un banc : un `dist` périmé ne les
    concerne pas."""
    _poser(_front(recette) / "index.html", HIER)
    monkeypatch.setattr(vc, "_jouer", lambda *_a, **_k: 0)

    code = vc.main(["--section", "unitaire", "lint", "dette"])

    assert code == 0
    assert "PÉRIMÉ" not in capsys.readouterr().out


def test_contre_epreuve_un_prerequis_seulement_absent_garde_son_comportement(
    recette: Path,
) -> None:
    """L'absence ne s'arrête pas avant le banc : la recette y va et dit « préalable absent »."""
    for dossier in (_front(recette) / "dist" / "index.html", _front(recette) / "dist"):
        dossier.unlink() if dossier.is_file() else dossier.rmdir()

    with pytest.raises(_BancAtteint):
        vc.main(["--section", "dashboard"])


def test_contre_epreuve_la_recette_et_verifier_disent_la_meme_peremption(
    recette: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Une seule définition : les lignes de la recette sont celles de `--verifier`."""
    _poser(_front(recette) / "index.html", HIER)
    _poser(_back(recette) / "uv.lock", HIER)
    assert pa.main(["--verifier"], recette) == 3
    verifier = capsys.readouterr().out.splitlines()

    assert vc.main(["--section", "dashboard"]) == 3
    corpus = capsys.readouterr().out.splitlines()

    ligne_perimee = [ligne for ligne in verifier if "->" in ligne or "PÉRIMÉ" in ligne
                     or "Les refaire" in ligne]
    assert ligne_perimee and all(ligne in corpus for ligne in ligne_perimee)


# --- ITEM 2 : `.venv` face à `uv.lock` ------------------------------------------------------------
def test_rouge_un_venv_plus_vieux_que_uv_lock_est_refait_et_dit_pourquoi(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    racine = _banc_jetable(tmp_path)
    _poser(_back(racine) / "uv.lock", HIER)  # le verrou change APRÈS la synchronisation (T0)
    executeur = _Executeur()

    assert pa.preparer(racine, executeur, _chercher) == 0

    # seul `uv sync` du banc-vert est rejoué : le banc-rouge est à jour
    assert _appels(executeur, racine) == [("banc-vert", "sync", "--frozen", "--offline")]
    sortie = capsys.readouterr().out
    assert "périmé" in sortie and ".venv" in sortie and "uv.lock" in sortie
    assert pa._jour(T0) in sortie and pa._jour(HIER) in sortie, "les deux dates se disent"


def test_rouge_verifier_rend_3_nomme_le_venv_perime_et_ne_joue_rien(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    racine = _banc_jetable(tmp_path)
    _poser(_back(racine, "banc-rouge") / "uv.lock", HIER)
    avant = (_back(racine, "banc-rouge") / ".venv").stat().st_mtime

    assert pa.main(["--verifier"], racine) == 3

    sortie = capsys.readouterr().out
    assert "PÉRIMÉ" in sortie and "banc-rouge : environnement Python des essais" in sortie
    assert pa.COMMANDE in sortie
    assert (_back(racine, "banc-rouge") / ".venv").stat().st_mtime == avant


def test_vert_un_venv_plus_frais_que_uv_lock_n_est_pas_refait(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    racine = _banc_jetable(tmp_path)
    _poser(_back(racine) / "uv.lock", HIER)
    _dater(_back(racine) / ".venv", RECENT)  # synchronisé après le dernier changement du verrou
    executeur = _Executeur()

    assert pa.preparer(racine, executeur, _chercher) == 0

    assert executeur.appels == []
    assert "arbre déjà prêt" in capsys.readouterr().out
    assert pa.main(["--verifier"], racine) == 0


def test_contre_epreuve_un_uv_sync_qui_ne_change_rien_ne_laisse_pas_le_venv_perime(
    tmp_path: Path,
) -> None:
    """Cas réel : un verrou ré-écrit à l'identique (checkout), `uv sync` ne touche rien. Sans la
    date posée après la synchronisation, la préparation échouerait (code 1) à chaque appel."""
    racine = _banc_jetable(tmp_path)
    _poser(_back(racine) / "uv.lock", HIER)
    assert pa.preparer(racine, _Executeur(uv_ne_change_rien=True), _chercher) == 0

    suite = _Executeur()
    assert pa.preparer(racine, suite, _chercher) == 0

    assert suite.appels == []
    assert pa.a_preparer(racine) == []


def test_contre_epreuve_une_installation_recente_dans_site_packages_compte(tmp_path: Path) -> None:
    racine = _banc_jetable(tmp_path)
    _poser(_back(racine) / "uv.lock", HIER)
    _poser(_back(racine) / ".venv" / "Lib" / "site-packages", RECENT)  # un paquet installé depuis

    assert pa.a_preparer(racine) == []


def test_contre_epreuve_sans_uv_lock_le_venv_n_est_jamais_perime(tmp_path: Path) -> None:
    racine = _banc_jetable(tmp_path)
    (_back(racine) / "uv.lock").unlink()

    assert pa.a_preparer(racine) == []


def test_contre_epreuve_un_venv_absent_reste_dit_absent_et_n_est_pas_perime(tmp_path: Path) -> None:
    racine = _banc_jetable(tmp_path)
    _poser(_back(racine) / "uv.lock", HIER)
    for chemin in sorted((_back(racine) / ".venv").rglob("*"), reverse=True):
        chemin.unlink() if chemin.is_file() else chemin.rmdir()
    (_back(racine) / ".venv").rmdir()

    assert [(e.libelle, raison) for e, raison in pa.a_preparer(racine)] == [
        ("banc-vert : environnement Python des essais", "absent")
    ]
    assert pa.prerequis_perimes(racine) == []

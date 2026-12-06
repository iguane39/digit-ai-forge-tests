"""Build périmé du 06/12/2026 — `preparer_arbre.py` refait le build d'un banc dont `dist` est plus
ancien que ses sources.

Fait mesuré le 06/12/2026 par la session pilote : dans l'arbre principal, le fichier
`fixtures/banc-vert/frontend/dist/index.html` datait du 12/08/2026 alors que `frontend/index.html`
avait changé le 05/12/2026 (accommodation V30). `preparer_arbre.py` ne rejouait `npm run build` que
si `dist` était ABSENT : la recette entière a servi un build périmé et rendu 3 refus V30 bloquants
(« champ_bouton_desaligne » sur /commandes, /commandes/:id et /admin), deux fois de suite, quand
l'arbre neuf d'un autre agent en rendait 0. `banc-rouge` avait le même retard (dist du 12/08,
sources du 14/11).

Décision : un produit plus ancien que ce dont il dérive est périmé. `dist` face aux fichiers suivis
par git sous `frontend/` (hors `dist` et `node_modules`), `node_modules` face à `package-lock.json`.
L'empreinte est le mtime disque (voir le commentaire de `recette/preparer_arbre.py`).

Sens prouvés, sur un banc jetable en dossier temporaire (dépôt git réel, fichiers datés par
`os.utime`) :
  - ROUGE  — `dist` plus vieux qu'une source suivie : la préparation rejoue `npm run build` de CE
             banc seulement, et DIT pourquoi avec les deux dates ; `--verifier` rend 3 sans rien
             jouer ;
  - VERT   — `dist` plus frais que toutes les sources : rien n'est rejoué ;
  - CONTRE-ÉPREUVES — un fichier non suivi, plus récent, ne périme pas ; `dist` et `node_modules`
             ne sont jamais des sources ; un `public/` copié avec sa date d'origine ne fait pas
             passer un build frais pour vieux ; hors dépôt git, le repli reste sûr ; un build qui
             laisse `dist` périmé est un échec dit (code 1), jamais une boucle silencieuse.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from recette import preparer_arbre as pa

T0 = time.time() - 100_000  # l'état de départ : tout est daté d'il y a plus d'un jour
HIER = T0 + 50_000
RECENT = T0 + 90_000


def _dater(chemin: Path, horodatage: float) -> None:
    """Date `chemin` et, pour un dossier, tout son contenu."""
    cibles = [chemin, *chemin.rglob("*")] if chemin.is_dir() else [chemin]
    for cible in cibles:
        os.utime(cible, (horodatage, horodatage))


def _git(racine: Path, *argv: str) -> None:
    environnement = {cle: val for cle, val in os.environ.items() if not cle.startswith("GIT_")}
    subprocess.run(["git", "-C", str(racine), *argv], check=True, capture_output=True,
                   env=environnement)


def _banc_jetable(racine: Path, *, suivi: bool = True) -> Path:
    """Les deux bancs prêts, tout daté de T0, sous un dépôt git : `dist` et `node_modules` inclus
    dans l'index, pour prouver qu'ils ne comptent jamais comme sources."""
    for banc in pa.BANCS:
        base = racine / "fixtures" / banc
        (base / "backend" / ".venv").mkdir(parents=True)
        front = base / "frontend"
        (front / "src").mkdir(parents=True)
        (front / "public").mkdir()
        (front / "index.html").write_text("<html></html>", encoding="utf-8")
        (front / "src" / "main.jsx").write_text("export {};\n", encoding="utf-8")
        (front / "package-lock.json").write_text("{}", encoding="utf-8")
        (front / "public" / "apercu.html").write_text("<p>apercu</p>", encoding="utf-8")
        (front / "node_modules" / "paquet").mkdir(parents=True)
        (front / "node_modules" / "paquet" / "index.js").write_text("1", encoding="utf-8")
        (front / "dist" / "assets").mkdir(parents=True)
        (front / "dist" / "index.html").write_text("<html>build</html>", encoding="utf-8")
        (front / "dist" / "assets" / "app.js").write_text("1", encoding="utf-8")
    _dater(racine, T0)
    if suivi:
        _git(racine, "init", "-q")
        _git(racine, "add", "-A")
    return racine


def _front(racine: Path, banc: str = "banc-vert") -> Path:
    return racine / "fixtures" / banc / "frontend"


def _poser(fichier: Path, horodatage: float) -> None:
    os.utime(fichier, (horodatage, horodatage))


class _Executeur:
    """Joue les étapes comme l'outil : `npm run build` réécrit `dist` (date de maintenant)."""

    def __init__(self, *, build_inefficace: bool = False) -> None:
        self.appels: list[tuple[tuple[str, ...], Path]] = []
        self.build_inefficace = build_inefficace

    def __call__(self, argv: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        cwd = Path(str(options["cwd"]))
        commande = tuple(argv[1:])
        self.appels.append((commande, cwd))
        maintenant = time.time()
        if commande == ("run", "build") and not self.build_inefficace:
            (cwd / "dist" / "index.html").write_text("<html>neuf</html>", encoding="utf-8")
            _dater(cwd / "dist", maintenant)
        elif commande == ("ci", "--offline"):
            _dater(cwd / "node_modules", maintenant)
        return subprocess.CompletedProcess(argv, 0, "ok", "")


def _chercher(nom: str) -> str:
    return f"/outils/{nom}"


def _appels(executeur: _Executeur, racine: Path) -> list[tuple[str, ...]]:
    return [(cwd.relative_to(racine).parts[1], *commande) for commande, cwd in executeur.appels]


# --- ROUGE : l'état mesuré le 06/12/2026 ---------------------------------------------------------
def test_rouge_un_dist_plus_vieux_qu_une_source_suivie_est_refait_et_dit_pourquoi(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    racine = _banc_jetable(tmp_path)
    _poser(_front(racine) / "index.html", HIER)  # la source change APRÈS le build (T0)
    executeur = _Executeur()

    assert pa.preparer(racine, executeur, _chercher) == 0

    # seul le build du banc-vert est rejoué : le banc-rouge est à jour, node_modules aussi
    assert _appels(executeur, racine) == [("banc-vert", "run", "build")]
    sortie = capsys.readouterr().out
    assert "périmé" in sortie and "dist" in sortie and "index.html" in sortie
    assert pa._jour(T0) in sortie and pa._jour(HIER) in sortie, "les deux dates se disent"


def test_rouge_le_cas_du_06_12_une_source_du_src_plus_recente_que_dist(tmp_path: Path) -> None:
    racine = _banc_jetable(tmp_path)
    _poser(_front(racine) / "src" / "main.jsx", HIER)

    a_faire = pa.a_preparer(racine)

    assert [(e.libelle, raison.startswith("périmé")) for e, raison in a_faire] == [
        ("banc-vert : build du front", True)
    ]


def test_rouge_verifier_rend_3_nomme_le_perime_et_ne_joue_rien(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    racine = _banc_jetable(tmp_path)
    _poser(_front(racine, "banc-rouge") / "index.html", HIER)
    avant = (_front(racine, "banc-rouge") / "dist" / "index.html").stat().st_mtime

    assert pa.main(["--verifier"], racine) == 3

    sortie = capsys.readouterr().out
    assert "PÉRIMÉ" in sortie and "banc-rouge : build du front" in sortie
    assert pa.COMMANDE in sortie
    assert (_front(racine, "banc-rouge") / "dist" / "index.html").stat().st_mtime == avant


def test_rouge_un_node_modules_plus_vieux_que_package_lock_est_refait(tmp_path: Path) -> None:
    racine = _banc_jetable(tmp_path)
    _poser(_front(racine) / "package-lock.json", HIER)
    executeur = _Executeur()

    assert pa.preparer(racine, executeur, _chercher) == 0

    # `package-lock.json` est aussi une source suivie du build : dépendances d'abord, puis build
    assert _appels(executeur, racine) == [
        ("banc-vert", "ci", "--offline"), ("banc-vert", "run", "build")
    ]


# --- VERT : un arbre à jour ne rejoue rien -------------------------------------------------------
def test_vert_un_dist_plus_frais_que_toutes_les_sources_n_est_pas_refait(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    racine = _banc_jetable(tmp_path)
    _poser(_front(racine) / "index.html", HIER)
    _dater(_front(racine) / "dist", RECENT)  # build refait après la dernière source
    executeur = _Executeur()

    assert pa.preparer(racine, executeur, _chercher) == 0

    assert executeur.appels == []
    assert "arbre déjà prêt" in capsys.readouterr().out
    assert pa.main(["--verifier"], racine) == 0


def test_vert_apres_la_reconstruction_un_second_appel_ne_rejoue_rien(tmp_path: Path) -> None:
    racine = _banc_jetable(tmp_path)
    _poser(_front(racine) / "index.html", HIER)
    assert pa.preparer(racine, _Executeur(), _chercher) == 0

    suite = _Executeur()
    assert pa.preparer(racine, suite, _chercher) == 0

    assert suite.appels == []
    assert pa.a_preparer(racine) == []


# --- CONTRE-ÉPREUVES -----------------------------------------------------------------------------
def test_contre_epreuve_un_fichier_non_suivi_plus_recent_ne_perime_pas_dist(tmp_path: Path) -> None:
    racine = _banc_jetable(tmp_path)
    brouillon = _front(racine) / "test-results.txt"  # sortie d'un outil, jamais ajoutée à git
    brouillon.write_text("trace", encoding="utf-8")
    _poser(brouillon, RECENT)

    assert pa.a_preparer(racine) == []


def test_contre_epreuve_dist_et_node_modules_ne_sont_jamais_des_sources(tmp_path: Path) -> None:
    """Ils sont dans l'index git du banc jetable et plus récents que le build : sans effet."""
    racine = _banc_jetable(tmp_path)
    _poser(_front(racine) / "node_modules" / "paquet" / "index.js", RECENT)
    _poser(_front(racine) / "dist" / "assets" / "app.js", RECENT)

    sources = pa._sources_du_front(_front(racine))
    assert sources, "le dépôt de test suit bien des fichiers sous frontend/"
    assert not any({"dist", "node_modules"} & set(s.relative_to(_front(racine)).parts[:1])
                   for s in sources)
    assert pa.a_preparer(racine) == []


def test_contre_epreuve_un_public_copie_avec_sa_date_d_origine_ne_perime_pas_un_build_frais(
    tmp_path: Path,
) -> None:
    """Windows garde la date d'origine d'un fichier copié de `public/` : la date du build est la
    plus RÉCENTE de `dist`, pas la plus ancienne."""
    racine = _banc_jetable(tmp_path)
    _poser(_front(racine) / "index.html", HIER)
    dist = _front(racine) / "dist"
    _dater(dist, T0)  # apercu.html copié avec sa date d'origine
    _poser(dist / "index.html", RECENT)  # index.html est ÉCRIT par le build

    assert pa.a_preparer(racine) == []


def test_contre_epreuve_hors_depot_git_le_repli_juge_aussi_le_dist(tmp_path: Path) -> None:
    racine = _banc_jetable(tmp_path, suivi=False)
    _poser(_front(racine) / "src" / "main.jsx", HIER)

    assert [e.libelle for e, _ in pa.a_preparer(racine)] == ["banc-vert : build du front"]


def test_contre_epreuve_un_build_qui_laisse_dist_perime_est_un_echec_dit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    racine = _banc_jetable(tmp_path)
    _poser(_front(racine) / "index.html", HIER)
    executeur = _Executeur(build_inefficace=True)

    assert pa.preparer(racine, executeur, _chercher) == 1

    assert len(executeur.appels) == 1, "aucune boucle, aucune étape après l'échec"
    assert "ÉCHEC" in capsys.readouterr().out


def test_contre_epreuve_un_produit_absent_reste_dit_absent_et_n_est_pas_perime(
    tmp_path: Path,
) -> None:
    racine = _banc_jetable(tmp_path)
    (_front(racine) / "dist" / "assets" / "app.js").unlink()
    (_front(racine) / "dist" / "assets").rmdir()
    (_front(racine) / "dist" / "index.html").unlink()
    (_front(racine) / "dist").rmdir()

    assert [(e.libelle, raison) for e, raison in pa.a_preparer(racine)] == [
        ("banc-vert : build du front", "absent")
    ]
    assert [e.libelle for e in pa.prerequis_absents(racine)] == ["banc-vert : build du front"]

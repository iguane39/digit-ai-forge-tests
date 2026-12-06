"""Recette de la phase 1 — critère de sortie S-01, vérifié PAR EXÉCUTION.

Rejoue le framework sur la paire de bancs et vérifie, défaut par défaut :
  - sur le banc ROUGE : chaque défaut du corpus produit au moins un finding NOMMÉ ;
  - sur le banc VERT  : aucun finding BLOQUANT.

Précision du critère, posée le 2026-08-02 : le corpus disait « aucun finding ». À l époque
tous les findings étaient bloquants. Depuis, la mutation nomme ses survivants en sévérité
`signale` — nommés parce qu on ne masque rien, non bloquants parce que le SEUIL est le juge.
Un survivant résiduel au-dessus du seuil est une information, pas un échec. Le critère porte
donc sur les findings BLOQUANTS, et le compte des `signale` est affiché à part.

Un défaut détecté « globalement » ne compte pas : la détection doit porter sur des éléments
identifiés, sinon on retombe sur l absence silencieuse que le framework existe pour supprimer.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import functools
import http.server
import os
import re
import socketserver
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# La recette porte sur les bancs LOCAUX. Le `.env` de l operateur decrit une instance SERVIE
# (projet client en recette) : laisse actif, les pans accessibilite et visuel auditaient cette
# instance distante au lieu du banc — le banc VERT sortait alors a 10 findings bloquants et
# S-01 devenait ininterpretable. Neutralise ici, jamais lu par accident.
os.environ["FORGE_TESTS_BASE_URL"] = ""

from forge_tests import classes as noms_de_classes  # noqa: E402
from forge_tests.__main__ import analyser  # noqa: E402
from recette import preparer_arbre  # noqa: E402

RACINE = Path(__file__).resolve().parent.parent
ROUGE = RACINE / "fixtures" / "banc-rouge"
VERT = RACINE / "fixtures" / "banc-vert"

# Chaque défaut du corpus : son code, son pan, son libellé, le préfixe d identifiant qui prouve sa
# détection, et la CLASSE de finding qui le nomme.
#
# TF-0310 — la classe fait partie du contrat de l entrée depuis le 17/08. Le préfixe seul
# débordait : `interface:` (H-13) appariait aussi le `interface:ecart-servi:` de H-20, et
# `migration:` (H-05) appariait aussi le `migration:<nom>:retour` de classe `divergence`. Une
# entrée pouvait sortir [DETECTE] sur le défaut d une AUTRE — le corpus mesurait moins que ce
# qu il affiche, et la disparition du défaut propre à l entrée passait inaperçue. Le prix de ce
# contrat est assumé : une classe renommée par un adaptateur fait sortir son entrée en [MANQUE],
# ce qui est exactement ce qu on veut d un contrat (bruyant, jamais silencieux).

# TF-0334 — la classe se lit desormais dans `forge_tests.classes`, source unique des noms. Le
# littéral recopié ici ET dans l adaptateur laissait un renommage sortir en [MANQUE] sans dire
# POURQUOI : « l adaptateur ne détecte plus » et « la classe s appelle autrement » s écrivaient
# pareil. Les prefixes, eux, restent des litteraux : ils portent sur des IDENTIFIANTS d elements
# fabriques par le pan, pas sur un nom declare quelque part.
CORPUS = [
    ("D-01", "front", "parcours Front tronqué", ("route:", "element:"),
     (noms_de_classes.ELEMENT_NON_EXERCE,)),
    ("H-02", "api", "codes d erreur jamais exercés", ("code:",),
     (noms_de_classes.ELEMENT_NON_EXERCE,)),
    ("H-03", "api", "méthodes HTTP jamais atteintes", ("endpoint:",),
     (noms_de_classes.ELEMENT_NON_EXERCE,)),
    ("H-04", "data", "contraintes jamais violées", ("contrainte:",),
     (noms_de_classes.ELEMENT_NON_EXERCE,)),
    # La classe écarte ici le `migration:<nom>:retour` de classe `divergence` — une migration sans
    # section de retour est un autre défaut, dont le pendant au corpus est H-12.
    ("H-05", "migrations", "migrations ni inversées ni rejouées", ("migration:",),
     (noms_de_classes.ELEMENT_NON_EXERCE,)),
    ("H-06", "batch", "branches de rejet et reprise non parcourues", ("branche:", "rejet:"),
     (noms_de_classes.ELEMENT_NON_EXERCE,)),
    ("H-07", "fichiers", "chemins de parsing non exercés", ("chemin:",),
     (noms_de_classes.ELEMENT_NON_EXERCE,)),
    ("H-08", "back", "assertions permissives", ("mutant:", "seuil:back"),
     (noms_de_classes.MUTANT_SURVIVANT, noms_de_classes.SEUIL_NON_TENU)),
    ("H-09", "securite", "execution dynamique non signalee", ("securite:",),
     (noms_de_classes.SECURITE,)),
    ("H-10", "accessibilite", "controles sans nom accessible", ("a11y:",),
     (noms_de_classes.ACCESSIBILITE,)),
    ("H-11", "visuel", "regression visuelle de mise en page", ("visuel:",),
     (noms_de_classes.REGRESSION_VISUELLE,)),
    ("H-12", "migrations", "migration qui defait la precedente", ("divergence:migration:",),
     (noms_de_classes.DIVERGENCE,)),
    # La classe écarte ici l ecart servi/versionné de H-20, qui vit dans le même pan et sous le
    # même préfixe : c est le débordement qui a motivé TF-0310.
    ("H-13", "interface", "affordances inertes — bouton, lien et formulaire sans effet",
     ("interface:",), (noms_de_classes.AFFORDANCE_INERTE,)),
    # A-2 : le principe fondateur applique a l etage du MODULE. `app/recherche.py` du banc
    # rouge n est importe par aucun test : il doit sortir NOMME, jamais fondu dans un total.
    ("A-2", "back", "module source jamais importe par la suite", ("module-non-exerce:",),
     (noms_de_classes.MODULE_NON_EXERCE,)),
    # A-3 : un seuil n est opposable que s il attrape quelque chose. Le banc rouge porte des
    # modules metier dont la suite ne tue pas la moitie des mutants.
    ("A-3", "back", "seuil de mutation par module de logique metier viole",
     ("seuil:mutation-module:",), (noms_de_classes.SEUIL_NON_TENU,)),
    # A-4 : le parcours navigateur d une instance SERVIE — 404 sur lien, trace d exception
    # rendue, marqueur de contenu absent, erreur console, affordance sans le moindre ecouteur.
    ("A-4", "qualif", "instance servie : route en defaut et affordance sans effet",
     ("qualif:",), (noms_de_classes.ROUTE_EN_DEFAUT, noms_de_classes.AFFORDANCE_SANS_EFFET)),
    # TF-0200 (verdict O2 de l etude du 14/08) : le pan `prompts`, v0 STATIQUE et GRATUITE.
    # H-14 — un modele designe par un ALIAS mouvant : le systeme sous test change sans qu un
    # seul commit ne bouge (`claude-opus-4-1-20250805` retire le 2026-08-05, alias `-latest`
    # de Google remappes a dates fixes). H-15 — un prompt adressable qu AUCUN cas n exerce.
    ("H-14", "prompts", "modele designe par un alias mouvant, jamais epingle", ("modele:",),
     (noms_de_classes.MODELE_NON_EPINGLE,)),
    ("H-15", "prompts", "prompt adressable sans aucun cas au corpus", ("prompt:",),
     (noms_de_classes.ELEMENT_NON_EXERCE,)),
    # TF-0203 (precision humaine du 14/08 : « un produit trigger, l enclenchement de batch »).
    # Le pan `batch` mesurait l INTERIEUR du traitement en supposant qu il demarre. Le banc
    # rouge porte un lot qu aucun declencheur n atteint : le constat sortait bien du pan, mais
    # n etait declare dans AUCUNE entree de ce corpus — un defaut detecte hors contrat n est
    # pas un defaut couvert.
    ("H-16", "batch", "traitement par lot qu aucun declencheur n enclenche",
     ("job-sans-declencheur", "trigger:"), (noms_de_classes.JOB_SANS_DECLENCHEUR,)),
    # TF-0293 — le pan `i18n` (TF-0284) etait prouve par 21 tests et par ses deux bancs, mais
    # ABSENT de ce corpus : la recette qui prononce S-01 ne le mesurait pas. Ses pages sont
    # portees au BUILD SERVI des bancs historiques (`dist\`), et ses TROIS defauts — les trois
    # payes en production le 15/08, chacun trouve a la main en quelques minutes — recoivent ici
    # l entree qu ils n avaient pas. Les prefixes DISTINGUENT les trois : un seul `i18n:` aurait
    # fait passer les trois pour couverts des que l un sortait, ce qui est exactement l absence
    # silencieuse que ce corpus existe pour supprimer.
    ("H-17", "i18n", "route servie dans une locale et pas dans une autre",
     ("i18n:route:en:/tarifs",), (noms_de_classes.I18N,)),
    ("H-18", "i18n", "menu d une locale ampute par rapport au menu le plus riche",
     ("i18n:navigation:",), (noms_de_classes.I18N,)),
    ("H-19", "i18n", "page servie sous une locale non francaise avec du contenu francais",
     ("i18n:route:en:/blog",), (noms_de_classes.I18N,)),
    # TF-0300 — l ecart SERVI <-> VERSIONNE (TF-0288) n avait au corpus AUCUNE entree : ses
    # branches PASS et SKIP etaient mesurees par la recette sur les deux bancs, mais la branche
    # qui ACCUSE ne reposait que sur pytest. Exactement l ecart que TF-0293 vient de fermer pour
    # le pan i18n. Le banc rouge porte donc desormais la source du site (`site/`) : son menu
    # anglais promet trois entrees de premier niveau quand `dist/en/index.html` n en sert que
    # deux — la page des tarifs, jamais deployee au menu. Le banc vert n a pas de source de site :
    # son controle reste en SKIP, et aucun constat nouveau n y apparait.
    #
    # Le prefixe est celui de la CLASSE, pas le `interface:` de H-13 : les deux se lisent dans le
    # meme pan, et un prefixe commun aurait fait passer H-13 pour couvert des que l ecart sort.
    # Le debordement INVERSE (`interface:` de H-13 appariant ce constat) etait declare ici en
    # commentaire faute de mecanisme : TF-0310 l a ferme, l appariement portant desormais aussi
    # sur la classe.
    ("H-20", "interface", "menu promis par la source versionnee et non servi par la production",
     ("interface:ecart-servi:",), (noms_de_classes.ECART_SERVI_VERSIONNE,)),
    # TF-3030 à TF-3037 — le pan `gestes` joue en navigateur, sur les pages servies `qualif-web/`,
    # un geste par famille de tests du front. Le banc rouge porte un défaut par famille, le banc
    # vert le geste réussi. Les préfixes distinguent les familles : un seul `geste:` ferait passer
    # les sept pour couvertes dès que l une sort. La famille g (droits par rôle, H-28) exige deux
    # sessions étiquetées et une matrice des droits, que le pan `qualif` des bancs lirait aussi :
    # elle se joue donc à part, sur `fixtures/droits/`, dans une seconde passe du seul pan
    # `gestes` (`analyser_droits`) dont les constats sont joints au rapport du banc (TF-3034).
    ("H-21", "gestes", "tri de colonne qui ne trie pas", ("geste:a3:",),
     (noms_de_classes.TRI_SANS_EFFET,)),
    ("H-22", "gestes", "page suivante qui remontre les memes lignes", ("geste:a4:",),
     (noms_de_classes.PAGINATION_SANS_EFFET,)),
    ("H-23", "gestes", "double clic sur l envoi qui ecrit deux fois", ("geste:d2:",),
     (noms_de_classes.DOUBLE_SOUMISSION_ACCEPTEE,)),
    ("H-24", "gestes", "donnee creee perdue au rechargement", ("geste:e:",),
     (noms_de_classes.DONNEE_PERDUE_AU_RECHARGEMENT,)),
    ("H-25", "gestes", "chargement sans etat intermediaire, liste dite vide", ("geste:h3:",),
     (noms_de_classes.CHARGEMENT_SANS_ETAT,)),
    ("H-26", "gestes", "etat ecrit dans l adresse et non relu au lien profond", ("geste:h4:",),
     (noms_de_classes.ETAT_D_ADRESSE_NON_RELU,)),
    ("H-27", "gestes", "montants restes en francais apres le passage en anglais", ("geste:i3:",),
     (noms_de_classes.FORMAT_CONTRAIRE_A_LA_LANGUE,)),
    ("H-28", "gestes", "action interdite au role montree a ce role et dont le clic aboutit",
     ("geste:g:",), (noms_de_classes.ACTION_INTERDITE_ACCOMPLIE,)),
]

# RT-8 — le lecteur SQL, verifie sur pieces. Ces cas ne passent par aucun banc : ils portent
# sur le decoupage lui-meme, et c est LUI qui fabriquait de fausses instructions. Un `;` dans
# un commentaire produisait une instruction jamais envoyee au moteur, donc une migration
# declaree non exercee — un FAIL a tort, constate en production sur `0004_catalogues.sql`.
LECTURE_SQL = [
    (
        "point-virgule dans un commentaire de ligne",
        "-- attention ; ce commentaire ne fabrique rien\nCREATE TABLE t (id INT);",
        ["CREATE TABLE t (id INT)"],
    ),
    (
        "point-virgule en fin de ligne commentee",
        "CREATE TABLE t (id INT);  -- fin de section ;\n",
        ["CREATE TABLE t (id INT)"],
    ),
    (
        "commentaire AU MILIEU d une instruction",
        "CREATE UNIQUE INDEX i\n  -- unicite stricte ; posee ici\n  ON t (c);",
        ["CREATE UNIQUE INDEX i ON t (c)"],
    ),
    (
        "commentaire de bloc porteur d un point-virgule",
        "/* note ; sur deux\n   lignes */\nALTER TABLE t ADD COLUMN c INT;",
        ["ALTER TABLE t ADD COLUMN c INT"],
    ),
    (
        "instruction precedee d un commentaire de tete (jadis rejetee en bloc)",
        "-- ce qui suit est une VRAIE instruction\nDROP INDEX i;",
        ["DROP INDEX i"],
    ),
    (
        "point-virgule dans un litteral de chaine",
        "COMMENT ON INDEX i IS 'un seul compte ; unicite metier';",
        ["COMMENT ON INDEX i IS 'un seul compte ; unicite metier'"],
    ),
    (
        "double tiret dans un litteral : ce n est pas un commentaire",
        "INSERT INTO t (c) VALUES ('a--b'); SELECT 1;",
        ["INSERT INTO t (c) VALUES ('a--b')", "SELECT 1"],
    ),
]


class _ServeurMuet(http.server.SimpleHTTPRequestHandler):
    """Serveur de fichiers silencieux : ses journaux noieraient le verdict de la recette."""

    def log_message(self, *_args: object) -> None:  # noqa: D102
        return


@contextlib.contextmanager
def servir(dossier: Path, gestionnaire: type = _ServeurMuet):
    """Sert `dossier` en HTTP sur un port libre — l instance SERVIE que le pan qualif exige.

    Le pan qualif juge une application EN SERVICE : il ne peut donc pas être exercé par un banc
    de fichiers, comme les onze autres pans. Le servir ici est ce qui rend le pan recevable à la
    recette au lieu d être « prouvé sur le produit et cru sur parole ». Le serveur est celui de
    la bibliothèque standard, le navigateur est réel, les erreurs console sont réelles, les 404
    sont réels — seul le PEUPLEMENT est écrit en dur dans les pages du banc, car peupler une
    application est la responsabilité du projet audité, pas du framework.
    """
    fabrique = functools.partial(gestionnaire, directory=str(dossier))
    serveur = socketserver.ThreadingTCPServer(("127.0.0.1", 0), fabrique)
    serveur.daemon_threads = True
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{serveur.server_address[1]}"
    finally:
        serveur.shutdown()
        serveur.server_close()


def analyser_servi(banc: Path) -> dict:
    """Analyse le banc AVEC son instance servie déclarée — sinon le pan qualif sortirait SKIP."""
    with servir(banc / "qualif-web") as url:
        os.environ["FORGE_TESTS_QUALIF_URL"] = url
        # TF-0138 — meme geste que QUALIF_URL ci-dessus, SCOPE au seul temps de l analyse : les
        # DEUX bancs portent `trace: "off"` dans leur propre playwright.config (fixe avant que
        # `_mode_trace` respecte le choix du projet, TF-0132). Sans cette variable, le pan front
        # declare desormais — a raison — la couverture NON MESURABLE plutot que nulle (TF-0138),
        # mais la recette redevient alors aveugle a D-01 (le parcours front tronque du banc
        # rouge n a plus aucun moyen d etre CONSTATE) et ne peut plus prouver que le banc vert
        # est exerce a 100 % — seulement qu il ne dit rien. Le poste qui rejoue la recette n a
        # pas la contrainte poste-client de TF-0132 (ecriture de trace bloquee) : forcer la
        # mesure ici est le mot de l OPERATEUR de la recette. `pop` en `finally`, comme
        # QUALIF_URL : un module-level serait importe par d autres tests (test_tf_0116,
        # test_tf_0136) et polluerait leur process pytest entier — constate en fixture rouge
        # sur `tests/test_tf_0132.py`, qui verifie precisement l ABSENCE de cette variable.
        os.environ["FORGE_TESTS_PLAYWRIGHT_TRACE"] = "on"
        # TF-0763 — D-34 (01/09) a rendu le pan `mutation` A LA DEMANDE. La decision porte sur
        # les PRODUITS audites : « une campagne se joue avant un passage en production, apres
        # plusieurs modifications ». Elle ne dit rien de la RECETTE DE LA FORGE, qui n audite pas
        # un produit mais prouve que le pan attrape ce qu il doit attraper. Livree sans ce mot,
        # la recette a perdu le meme jour deux defauts du corpus — H-08 (assertions permissives)
        # et A-3 (seuil de mutation par module) — et rendait ECHEC 21/23 pour une raison qui
        # n etait PAS un defaut du framework : le pan n etait simplement plus joue. La recette
        # DEMANDE donc la campagne, explicitement, sur les deux bancs — c est le seul endroit du
        # depot ou la mutation n est pas « a la demande » mais OBLIGATOIRE, parce que c est elle
        # qui la met a l epreuve. Le cout est assume : la recette est une porte, pas une boucle.
        mutation_avant = os.environ.get("FORGE_TESTS_MUTATION")
        os.environ["FORGE_TESTS_MUTATION"] = "1"
        # TF-3032 / TF-3033 — la double soumission et l aller-retour ÉCRIVENT : le pan `gestes` ne
        # les joue que sur une instance déclarée modifiable. Les pages servies des bancs n ont pas
        # de service d écriture (un POST y rend 501, la donnée vit dans le navigateur) : les écrire
        # ne coûte rien, et c est le mot de l OPÉRATEUR de la recette, scopé au temps de l analyse.
        os.environ["FORGE_TESTS_GESTES_ECRITURE"] = "1"
        try:
            rapport = analyser(banc)
            joindre_droits(rapport, banc)
            return rapport
        finally:
            os.environ.pop("FORGE_TESTS_QUALIF_URL", None)
            os.environ.pop("FORGE_TESTS_PLAYWRIGHT_TRACE", None)
            os.environ.pop("FORGE_TESTS_GESTES_ECRITURE", None)
            if mutation_avant is None:
                os.environ.pop("FORGE_TESTS_MUTATION", None)
            else:
                os.environ["FORGE_TESTS_MUTATION"] = mutation_avant


# --- Famille g (droits par rôle), au banc : TF-3034 ---------------------------------------------
DROITS = RACINE / "fixtures" / "droits"

#: Le serveur du banc VERT refuse (403) ce que la matrice interdit au lecteur ; celui du banc ROUGE
#: l accepte (200), c est ce qui fait ABOUTIR le clic du défaut planté.
GARDE_SERVEUR = {"banc-rouge": False, "banc-vert": True}


class _ServeurDroits(_ServeurMuet):
    """Une instance qui répond aux écritures de la matrice selon le cookie `session` du rôle."""

    garde = False

    def _ecrire(self) -> None:
        import http.cookies

        chemin = self.path.split("?")[0]
        cookies = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        role = cookies["session"].value if "session" in cookies else "anonyme"
        if not re.fullmatch(r"/api/commandes/\d+(/archive)?", chemin):
            code = 404
        elif self.garde and role != "admin":
            code = 403
        else:
            code = 200
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_DELETE = _ecrire
    do_POST = _ecrire


@contextlib.contextmanager
def _environnement(**valeurs: str):
    """Pose des variables d environnement le temps d un bloc, et rend les précédentes."""
    avant = {cle: os.environ.get(cle) for cle in valeurs}
    os.environ.update(valeurs)
    try:
        yield
    finally:
        for cle, ancienne in avant.items():
            if ancienne is None:
                os.environ.pop(cle, None)
            else:
                os.environ[cle] = ancienne


def analyser_droits(nom_banc: str):
    """Le pan `gestes` seul, sous les deux sessions étiquetées et la matrice des droits du banc.

    Deux sessions et une matrice changeraient ce que le pan `qualif` mesure sur le banc (couverture
    par rôle, contrôles de la matrice) : la seconde passe ne joue donc QUE `gestes`, sur ses propres
    pages (`fixtures/droits/<banc>/`), dans un projet jetable qui ne porte que la matrice. Les
    variables ne vivent que le temps de la passe : la première passe, jouée avant, ne les voit pas.
    """
    import shutil
    import tempfile

    from forge_tests.adaptateurs import gestes

    gestionnaire = type(
        "ServeurDroits", (_ServeurDroits,), {"garde": GARDE_SERVEUR.get(nom_banc, False)}
    )
    with tempfile.TemporaryDirectory() as temporaire:
        projet = Path(temporaire) / "projet"
        (projet / "forge").mkdir(parents=True)
        shutil.copyfile(DROITS / "matrice-droits.json", projet / "forge" / "matrice-droits.json")
        with servir(DROITS / nom_banc, gestionnaire) as url:
            sessions = ",".join(
                f"{role}={DROITS / 'sessions' / (role + '.json')}" for role in ("admin", "lecteur")
            )
            with _environnement(
                FORGE_TESTS_QUALIF_URL=url,
                FORGE_TESTS_QUALIF_STORAGE_STATES=sessions,
                FORGE_TESTS_GESTES_ECRITURE="1",
            ):
                return gestes.analyser(projet)


def joindre_droits(rapport: dict, banc: Path) -> None:
    """Joint au rapport du banc les constats de la famille g, jouée à part (H-28).

    `droits_par_role` porte la lecture de la famille (exercée ou non, verdict, motif) : un banc
    vert dont la famille ne serait pas jouée passerait pour propre sans rien prouver.
    """
    from dataclasses import asdict

    if not (DROITS / banc.name).is_dir():
        return
    sortie = analyser_droits(banc.name)
    rapport["droits_par_role"] = ((sortie.surface or {}).get("familles") or {}).get("g")
    rapport["droits_par_role_verdict"] = sortie.verdict
    rapport["findings"].extend({**asdict(f), "pan": sortie.pan} for f in sortie.findings)
    if any(f.severite == "bloquant" for f in sortie.findings):
        rapport["verdict"] = "FAIL"


def verifier_divergences() -> int:
    """RT-9 / RT-10 — l analyse statique des divergences, vérifiée sur pièces.

    Les deux cas viennent d un produit réel et ne passent par aucun banc : le premier porte sur
    la RÉSOLUTION d un appel, le second sur l EXCLUSION d un montage. Tous deux se jouent sur
    du texte source, pas sur une exécution — les vérifier ici est le seul moyen de les empêcher
    de pourrir en silence.
    """
    import tempfile

    from forge_tests.adaptateurs.api import _montages, _sous_montage
    from forge_tests.invariants import codes_par_fonction

    echecs = 0
    print("-" * 78)
    print("  RT-9 / RT-10 — divergences : garde deportee resolue, montage statique exclu")

    source = '''
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles

app = FastAPI()


def _refuser_doublon() -> None:
    raise HTTPException(status_code=409, detail="deja enregistre")


def _valider(x) -> None:
    if not x:
        raise HTTPException(status_code=400, detail="vide")


@app.post("/api/comptes", responses={201: {}, 400: {}, 409: {}})
def creer(corps: dict) -> dict:
    _valider(corps.get("nom"))
    if corps.get("nom") in ("deja",):
        _refuser_doublon()
    return corps


@app.get("/api/comptes", responses={200: {}})
def lister() -> dict:
    return {}


app.mount("/static", StaticFiles(directory="ui/static"), name="static")
'''
    with tempfile.TemporaryDirectory() as temporaire:
        racine = Path(temporaire)
        (racine / "backend" / "app").mkdir(parents=True)
        fichier = racine / "backend" / "app" / "main.py"
        fichier.write_text(source, encoding="utf-8")

        codes = codes_par_fonction(fichier)
        cas = [
            ("un helper local qui leve 409 est une garde de la route (RT-9)",
             409 in codes.get("creer", set())),
            ("un helper local qui leve 400 l est aussi, meme derriere un `if`",
             400 in codes.get("creer", set())),
            ("une route qui ne leve rien n herite d aucun code",
             not codes.get("lister")),
            ("le helper lui-meme garde ses propres codes",
             codes.get("_refuser_doublon") == {409}),
        ]
        prefixes = _montages(racine)
        cas.extend(
            [
                ("le montage `/static` est reconnu (RT-10)", prefixes == ["/static"]),
                ("un code emis sous le montage est EXCLU du controle de divergence",
                 _sous_montage("code:GET /static/app.js=200", prefixes)),
                ("le montage lui-meme est exclu", _sous_montage("code:GET /static=404", prefixes)),
                ("une vraie route de meme prefixe textuel n est PAS exclue",
                 not _sous_montage("code:GET /statistiques=200", prefixes)),
                ("sans montage, aucune exclusion", not _sous_montage("code:GET /x=200", [])),
            ]
        )
    for libelle, ok in cas:
        echecs += not ok
        print(f"  [{'OK     ' if ok else 'ECHEC  '}] {libelle}")
    return echecs


def verifier_gardes_multi_modules() -> int:
    """TF-0135 — les gardes d une route sont lues sur TOUS les modules, jamais le seul main.py.

    Repro Produit-01 : une app a routeurs (main.py qui ne fait qu `include_router`, les GET/POST
    et leurs gardes vivant dans `app/api/routes_admin.py`) faisait ressortir la table des
    handlers VIDE — `fonction` valait None pour toute route, et `code in (400, 409) and code
    not in gardes` devenait vrai pour TOUT code declare. Trois findings BLOQUANTS faux sur un
    code dont les trois handlers levent bien leur code dans leur PROPRE corps.

    Fixture a double sens : le TEMOIN rejoue le comportement D AVANT (main.py seul) sur les
    memes pieces et prouve qu il produit bien les findings faux — sans ce temoin, le controle
    APRES ne prouverait rien. Le second cas (route enregistree par `add_api_route`, que l AST
    ne reconnait pas comme decorateur) reste NON RESOLU meme apres correctif : il doit degrader
    en NON_JUGE motive, jamais retomber en finding bloquant.
    """
    import tempfile

    from forge_tests.adaptateurs.api import _divergences_gardes, _fichiers_sources
    from forge_tests.invariants import codes_par_fonction, handlers
    from forge_tests.noyau import Element

    echecs = 0
    print("-" * 78)
    print("  TF-0135 — gardes d une route a routeurs : lues sur tous les modules,"
          " jamais main.py seul")

    main_py = (
        "from fastapi import FastAPI\n"
        "from app.api import routes_admin\n"
        "\n"
        "app = FastAPI()\n"
        "app.include_router(routes_admin.router)\n"
    )
    routes_admin_py = (
        "from fastapi import APIRouter, HTTPException\n"
        "\n"
        "router = APIRouter()\n"
        "\n"
        "\n"
        "def _refuser_deja_revoquee() -> None:\n"
        "    raise HTTPException(status_code=409, detail=\"deja revoquee\")\n"
        "\n"
        "\n"
        "@router.post(\"/admin/revoke\", responses={200: {}, 409: {}})\n"
        "def revoke_endpoint(demande_id: int) -> dict:\n"
        "    if demande_id < 0:\n"
        "        _refuser_deja_revoquee()\n"
        "    return {\"id\": demande_id}\n"
        "\n"
        "\n"
        "def reassign_endpoint(demande_id: int) -> dict:\n"
        "    if demande_id < 0:\n"
        "        raise HTTPException(status_code=409, detail=\"deja reassignee\")\n"
        "    return {\"id\": demande_id}\n"
        "\n"
        "\n"
        "router.add_api_route(\n"
        "    \"/admin/reassign\", reassign_endpoint, methods=[\"POST\"],"
        " responses={200: {}, 409: {}}\n"
        ")\n"
    )

    with tempfile.TemporaryDirectory() as temporaire:
        racine = Path(temporaire)
        (racine / "backend" / "app" / "api").mkdir(parents=True)
        (racine / "backend" / "app" / "main.py").write_text(main_py, encoding="utf-8")
        (racine / "backend" / "app" / "api" / "routes_admin.py").write_text(
            routes_admin_py, encoding="utf-8"
        )
        source_main = racine / "backend" / "app" / "main.py"

        inv = [
            Element(
                "code:POST /admin/revoke=409", "api", "POST /admin/revoke -> 409",
                str(source_main),
            ),
            Element(
                "code:POST /admin/reassign=409", "api", "POST /admin/reassign -> 409",
                str(source_main),
            ),
        ]

        # TEMOIN — comportement D AVANT TF-0135, rejoue LITTERALEMENT (main.py seul, et le
        # `fonction or ""` qui degradait un handler non resolu en gardes VIDES au lieu de
        # suspendre le jugement) : la table est VIDE, tout code 400/409 declare devient une
        # divergence BLOQUANTE fausse. C est le bug REEL constate — `_divergences_gardes`
        # inclut deja le correctif et ne peut donc pas servir de temoin du bug.
        table_avant = handlers(source_main)
        gardes_avant = codes_par_fonction(source_main)
        findings_avant = []
        for element in inv:
            signature, code_txt = element.id[len("code:") :].rsplit("=", 1)
            methode, chemin = signature.split(" ", 1)
            code = int(code_txt)
            fonction = table_avant.get((methode, chemin))
            gardes = gardes_avant.get(fonction or "", set())
            if code in (400, 409) and code not in gardes:
                findings_avant.append(element.id)

        # APRES — tous les modules source sont lus.
        sources = _fichiers_sources(racine)
        table = handlers(sources)
        gardes = codes_par_fonction(sources)
        # TF-0728 : le croisement avec la couverture DYNAMIQUE prend un quatrieme terme. Ce cas
        # ne mesure QUE la resolution des gardes multi-modules : la couverture y est VIDE, sinon
        # les deux mecanismes se masqueraient l un l autre.
        findings, non_juge, _confirmes = _divergences_gardes(
            inv, table, gardes, source_main, set()
        )

        cas = [
            ("TEMOIN rouge : main.py seul -> 2 findings BLOQUANTS faux (le bug reel constate)",
             len(findings_avant) == 2),
            ("_fichiers_sources decouvre le fichier de routeur, pas le seul main.py",
             any(p.name == "routes_admin.py" for p in sources)),
            ("APRES correctif : la route decoree et sa garde deportee sont resolues -> 0 finding",
             not [f for f in findings if "admin/revoke" in f.id]),
            ("APRES correctif : la route enregistree par add_api_route reste NON RESOLUE "
             "(limite declaree de l AST) mais ne devient PAS bloquante",
             not [f for f in findings if "admin/reassign" in f.id]),
            ("le cas non resolu degrade en NON_JUGE, motive et nomme, jamais en silence",
             any("admin/reassign" in m and "409" in m for m in non_juge)),
            ("aucun finding bloquant residuel sur l ensemble du cas", not findings),
        ]
        for libelle, ok in cas:
            echecs += not ok
            print(f"  [{'OK     ' if ok else 'ECHEC  '}] {libelle}")
    return echecs


def _empreintes(banc: Path) -> dict[str, str]:
    """SHA-256 de chaque source du banc — la seule preuve recevable de « lecture seule ».

    TF-0116 : le paquet muté est DÉCOUVERT (`forge_tests.disposition.paquet_sources`), plus
    supposé sous `backend/app` — voir `forge_tests/adaptateurs/mutation.py`. Une empreinte
    figée sur `backend/app` dériverait silencieusement de ce que la mutation altère RÉELLEMENT
    dès qu un projet (ou un banc futur) range son paquet ailleurs ; ce contrôle suit donc la
    même découverte, avec le même repli.
    """
    import hashlib

    from forge_tests.disposition import paquet_sources

    racine = paquet_sources(banc) or (banc / "backend" / "app")
    return {
        chemin.as_posix(): hashlib.sha256(chemin.read_bytes()).hexdigest()
        for chemin in sorted(racine.rglob("*.py"))
    }


def alterations(empreintes_avant: dict[Path, dict[str, str]]) -> list[str]:
    """G-1 — fichiers dont l empreinte a changé depuis `empreintes_avant` : altération résiduelle
    du banc après audit, nommée. Isolée de `main()` pour rester vérifiable sans payer le prix
    d un audit complet (TF-0116) : un banc et un instantané suffisent à l exercer.
    """
    return [
        f"{banc.name}/{chemin}"
        for banc, avant in empreintes_avant.items()
        for chemin, empreinte in avant.items()
        if _empreintes(banc).get(chemin) != empreinte
    ]


def _fichiers_de_l_arbre(racine: Path) -> list[str] | None:
    """Chemins que git connaît : suivis, plus non suivis NON ignorés. `None` si git est muet.

    TF-0294 — le périmètre est celui de git, et c est ce qui rend l empreinte honnête. La recette
    écrit légitimement pendant qu elle tourne : `__pycache__`, caches de pytest et de ruff,
    traces de navigateur, `test-results\\` des bancs — tout cela est IGNORÉ par le `.gitignore`
    du dépôt, donc absent du relevé. Ce qui reste est exactement ce qu une campagne concurrente
    éditerait : du code, des tests, des fixtures, un registre.
    """
    import subprocess

    fichiers: list[str] = []
    for arguments in (["ls-files"], ["ls-files", "--others", "--exclude-standard"]):
        try:
            resultat = subprocess.run(
                ["git", "-C", str(racine), *arguments],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if resultat.returncode != 0:
            return None
        fichiers.extend(ligne.strip() for ligne in resultat.stdout.splitlines() if ligne.strip())
    return sorted(set(fichiers))


def empreinte_arbre(racine: Path | None = None) -> dict[str, str] | None:
    """SHA-256 de chaque fichier de l arbre de travail. `None` = empreinte NON RELEVÉE.

    `None` et `{}` ne disent pas la même chose : le premier est « git n a pas répondu, la
    stabilité n est pas mesurable », le second « un arbre sans aucun fichier ». Les confondre
    ferait passer une non-mesure pour une mesure rassurante — le silence que ce dépôt interdit.
    """
    import hashlib

    cible = racine or RACINE
    fichiers = _fichiers_de_l_arbre(cible)
    if fichiers is None:
        return None
    empreintes: dict[str, str] = {}
    for relatif in fichiers:
        chemin = cible / relatif
        try:
            empreintes[relatif] = hashlib.sha256(chemin.read_bytes()).hexdigest()
        except OSError:
            # Un fichier listé par git mais illisible à l instant du relevé : ABSENT du relevé,
            # donc vu comme « disparu » au second passage s il l était au premier. C est le
            # comportement voulu : un fichier qui va et vient sous la recette est une instabilité.
            continue
    return empreintes


def instabilites(
    avant: dict[str, str] | None,
    apres: dict[str, str] | None,
    deja_nommes: list[str] | None = None,
) -> list[str]:
    """TF-0294 — ce qui a bougé dans l arbre entre deux relevés, nommé fichier par fichier.

    `deja_nommes` reçoit les altérations G-1 (`alterations`) : un source de banc que la
    restauration après mutation n a pas rendu à l octet près est un ÉCHEC MESURÉ de la recette,
    déjà nommé par la section `corpus`. Le compter ici une seconde fois transformerait une
    régression réelle en « arbre instable, verdict refusé » — c est-à-dire masquerait précisément
    ce que la recette venait de trouver.
    """
    if avant is None or apres is None:
        return []
    ecartes = [nomme.replace("\\", "/") for nomme in (deja_nommes or [])]
    bouges: list[str] = []
    for relatif in sorted(set(avant) | set(apres)):
        if relatif not in apres:
            etat = "disparu"
        elif relatif not in avant:
            etat = "apparu"
        elif avant[relatif] != apres[relatif]:
            etat = "modifie"
        else:
            continue
        if any(nomme.endswith(relatif) for nomme in ecartes):
            continue
        bouges.append(f"{relatif} ({etat})")
    return bouges


def verifier_lecture_seule() -> int:
    """G-1 — la mutation restaure le source A L OCTET PRES, fins de ligne comprises.

    Le 2026-08-06, un audit d ASD Mail Manager a laissé **23 fichiers source du produit
    modifiés**. La mutation avait bien été défaite ; c est la restauration qui écrivait par
    `Path.write_text`, lequel traduit `\\n` en `os.linesep` — les modules en LF ressortaient en
    CRLF. Aucun banc ne pouvait le voir : leurs sources sont déjà en CRLF sur cette machine, et
    le périmètre d avant A-1 ne touchait que huit modules déjà convertis par un audit antérieur.

    Le cas est donc vérifié sur pièces, avec un fichier en LF **et** un fichier en CRLF, sur le
    chemin d écriture réel de l adaptateur (`poser`, `restaurer`).
    """
    import tempfile

    from forge_tests.adaptateurs.mutation import Mutant, appliquer, poser, restaurer

    echecs = 0
    print("-" * 78)
    print("  G-1 — lecture seule : la mutation restaure le source a l OCTET PRES")

    corps = "def f(x):\n    if x > 0:\n        return x + 1\n    return 0\n"
    cas: list[tuple[str, bool]] = []
    with tempfile.TemporaryDirectory() as temporaire:
        for style, fins in (("LF", b"\n"), ("CRLF", b"\r\n")):
            fichier = Path(temporaire) / f"module_{style}.py"
            attendu = corps.replace("\n", fins.decode())
            fichier.write_bytes(attendu.encode("utf-8"))
            avant = fichier.read_bytes()

            texte = fichier.read_text(encoding="utf-8")
            mutant = Mutant(fichier.name, 1, texte.splitlines()[1].find(" > "), " > ", " >= ")
            poser(fichier, appliquer(texte, mutant))
            mute = fichier.read_bytes() != avant
            reecrits = restaurer({fichier: avant})
            cas.append((f"le mutant est bien pose sur un fichier en {style}", mute))
            cas.append(
                (f"apres restauration, le fichier en {style} est identique a l octet pres",
                 fichier.read_bytes() == avant)
            )
            cas.append(
                (f"la restauration d un fichier en {style} se DECLARE (fichier reecrit)",
                 reecrits == [fichier])
            )

            # Le chemin fautif, pour prouver que le cas DISCRIMINE : `write_text` ne preserve
            # pas les octets d un fichier en LF sur une plateforme ou os.linesep vaut CRLF.
            fichier.write_text(texte, encoding="utf-8")
            identique = fichier.read_bytes() == avant
            marque = "preserve" if identique else "ALTERE"
            print(f"             (temoin : `write_text` {marque} un fichier en {style})")
            fichier.write_bytes(avant)
    for libelle, ok in cas:
        echecs += not ok
        print(f"  [{'OK     ' if ok else 'ECHEC  '}] {libelle}")
    return echecs


def verifier_chemins_de_couverture() -> int:
    """A-5 — tout pan non couvert sort un CHEMIN, pas seulement un motif.

    Aux bancs, TOUS les pans attendus sont couverts : le mécanisme n y est jamais exercé. Il l est
    ici sur un rapport sans aucune sortie d adaptateur — le cas où TOUS les pans manquent — car
    un chemin de couverture qui pourrit en silence rendrait la sortie d un audit partiel aussi
    inexploitable qu avant : une liste de manques au lieu d une liste de travaux.
    """
    from forge_tests.adaptateurs import PANS_ATTENDUS, REGISTRE
    from forge_tests.noyau import POUR_COUVRIR_DEFAUT, rapport

    echecs = 0
    print("-" * 78)
    print("  A-5 — pans non couverts : un chemin de couverture, jamais un constat seul")

    chemins = {
        module.PAN: module.POUR_COUVRIR
        for module in REGISTRE.values()
        if getattr(module, "POUR_COUVRIR", None)
    }
    vide = rapport([], PANS_ATTENDUS, pour_couvrir=chemins)
    entrees = vide["pans_non_couverts"]
    cas = [
        (f"les {len(PANS_ATTENDUS)} pans attendus sortent non couverts",
         len(entrees) == len(PANS_ATTENDUS)),
        ("chaque entree porte {pan, motif, pour_couvrir}",
         all({"pan", "motif", "pour_couvrir"} <= set(e) for e in entrees)),
        ("aucun chemin n est vide", all(e["pour_couvrir"].strip() for e in entrees)),
        ("aucun pan attendu ne retombe sur le chemin generique",
         not [e for e in entrees if e["pour_couvrir"] == POUR_COUVRIR_DEFAUT]),
        ("chaque adaptateur du registre declare son POUR_COUVRIR",
         len(chemins) == len({m.PAN for m in REGISTRE.values() if hasattr(m, "PAN")})),
    ]
    for libelle, ok in cas:
        echecs += not ok
        print(f"  [{'OK     ' if ok else 'ECHEC  '}] {libelle}")
    if not echecs:
        print(f"             -> {entrees[0]['pan']} : {entrees[0]['pour_couvrir'][:90]}…")
    return echecs


def verifier_reprise_apres_enrichissement() -> int:
    """A-5/A-7 — enrichir un champ du rapport ne doit pas casser la relecture des anciens.

    `pans_non_couverts` est passé de `["qualif"]` à `[{pan, motif, pour_couvrir}]`. Une reprise
    qui refuserait l ancienne forme transformerait une amélioration de rapport en rupture
    d outil : le rapport de la semaine dernière deviendrait illisible, et le cycle « première
    passe, saisie des identifiants, seconde passe » que la reprise existe pour permettre serait
    cassé au moment précis où il sert.
    """
    from forge_tests.adaptateurs import PANS_ATTENDUS
    from forge_tests.reprise import fusionner, pans_a_rejouer

    echecs = 0
    print("-" * 78)
    print("  A-5 / A-7 — reprise : les deux formes de `pans_non_couverts` restent relisibles")

    socle = {
        "findings": [], "adaptateurs": [{"pan": "api", "verdict": "PASS"}],
        "couverture_par_pan": {}, "non_testables": [],
    }
    neuf = {
        **socle,
        "pans_non_couverts": [{"pan": "qualif", "motif": "m", "pour_couvrir": "chemin qualif"}],
        "seuils": {"mutation_globale": {"valeur": 0.7}}, "modules": [{"module": "app/x.py"}],
    }
    ancien = {**socle, "pans_non_couverts": ["qualif"]}
    vide = {
        "adaptateurs": [], "couverture_par_pan": {}, "mutation": {}, "pans_non_couverts": [],
        "motifs_non_couverture": {}, "findings": [], "non_testables": [], "non_juge": [],
    }
    fusion = fusionner(neuf, vide, "r.json", ["qualif"], PANS_ATTENDUS)
    cas = [
        ("un rapport A-5 designe ses pans a rejouer", pans_a_rejouer(neuf) == ["qualif"]),
        ("un rapport ANTERIEUR a A-5 aussi", pans_a_rejouer(ancien) == ["qualif"]),
        ("la fusion reconstruit {pan, motif, pour_couvrir}",
         all({"pan", "motif", "pour_couvrir"} <= set(e) for e in fusion["pans_non_couverts"])),
        ("les seuils du rapport repris survivent a la fusion", bool(fusion["seuils"])),
        ("l inventaire de modules aussi", fusion["modules"] == [{"module": "app/x.py"}]),
    ]
    for libelle, ok in cas:
        echecs += not ok
        print(f"  [{'OK     ' if ok else 'ECHEC  '}] {libelle}")
    return echecs


def verifier_qualification() -> int:
    """RT-6a — un manque de CONFIGURATION doit devenir un non-testable nommé, pas un silence.

    Le mécanisme ne se déclenche que sur un projet réellement mal configuré : aucun banc ne
    peut donc l exercer. Il est vérifié ici sur pièces, faute de quoi il pourrait pourrir sans
    que rien ne le dise — exactement le genre d angle mort que le framework existe pour ôter.
    """
    from forge_tests import qualification
    from forge_tests.noyau import SortieAdaptateur

    echecs = 0
    print("-" * 78)
    print("  RT-6a — qualification : ce que la configuration absente rend non testable")

    traces = [
        ("KeyError Python", "KeyError: 'ZZ_JETON_CLIENT'", "ZZ_JETON_CLIENT"),
        ("message explicite", "RuntimeError: ZZ_CLE_API is not set", "ZZ_CLE_API"),
        ("pydantic-settings", "ZZ_MOT_DE_PASSE\n  Field required", "ZZ_MOT_DE_PASSE"),
        ("saut pytest", "SKIPPED [1] tests/test_x.py:4: requires ZZ_URL_TIERS", "ZZ_URL_TIERS"),
    ]
    for libelle, trace, attendu in traces:
        qualification.oublier("/projet-fictif")
        trouves = qualification.detecter("/projet-fictif", "backend", trace)
        ok = attendu in trouves
        echecs += not ok
        print(f"  [{'OK     ' if ok else 'ECHEC  '}] detection — {libelle} ({attendu})")

    # Une variable CITEE mais FOURNIE n est pas un manque : ce serait du bruit, pas un fait.
    os.environ["ZZ_DEJA_FOURNIE"] = "valeur"
    qualification.oublier("/projet-fictif")
    bruit = qualification.detecter("/projet-fictif", "backend", "KeyError: 'ZZ_DEJA_FOURNIE'")
    ok = not bruit
    echecs += not ok
    print(f"  [{'OK     ' if ok else 'ECHEC  '}] une variable FOURNIE n est pas declaree manquante")
    del os.environ["ZZ_DEJA_FOURNIE"]

    # Bout en bout : trace -> declaration -> non_testables portes par la sortie d adaptateur.
    qualification.oublier("/projet-fictif")
    qualification.detecter("/projet-fictif", "backend", "KeyError: 'ZZ_JETON_CLIENT'")
    sortie = SortieAdaptateur("api-fictif", "api", "/projet-fictif", "SKIP")
    qualification.qualifier([sortie], Path("/projet-fictif"), {})
    ok = bool(sortie.non_testables) and sortie.non_testables[0].champs_requis == ["ZZ_JETON_CLIENT"]
    echecs += not ok
    print(f"  [{'OK     ' if ok else 'ECHEC  '}] un pan SKIP mal configure porte ses champs_requis")
    qualification.oublier("/projet-fictif")
    return echecs


def verifier_champs_par_pan() -> int:
    """RT-13 — les champs d un pan SKIP sont les SIENS, jamais empruntes a un autre pan.

    Le domaine « acces » est un sac partage : l authentification y depose le compte, le pan
    `qualif` son URL d instance peuplee. Tout pan en SKIP repartait avec le sac entier — le pan
    `data` reclamait `FORGE_TESTS_QUALIF_URL`, qui ne l aurait jamais debloque. Cout mesure :
    16 actions `manuelle_utilisateur` fausses au rapport ASD du 07/08.

    Aucun banc ne peut l exercer : aux bancs, tous les pans sont couverts. Le cas est donc
    verifie sur pieces, avec sa contrepartie ROUGE — le champ EST bien dans le sac partage,
    faute de quoi le controle serait vide et ne prouverait rien.
    """
    from forge_tests import qualification
    from forge_tests.adaptateurs import REGISTRE as ADAPTATEURS
    from forge_tests.noyau import SortieAdaptateur

    echecs = 0
    print("-" * 78)
    print("  RT-13 — champs requis : chaque pan publie les SIENS, jamais ceux d un autre")

    cible = "/projet-fictif-rt13"
    qualification.oublier(cible)
    # Ce que les adaptateurs declarent vraiment quand ils ne peuvent pas mesurer : l URL de
    # l instance peuplee (pan `qualif`) et le compte de lecture (authentification).
    qualification.declarer(cible, "acces", ("FORGE_TESTS_QUALIF_URL",))
    qualification.declarer(cible, "acces", ("FORGE_TESTS_LOGIN", "FORGE_TESTS_PASSWORD"))
    # Une variable PROPRE AU PROJET, citee par une trace : aucun adaptateur ne la revendique.
    qualification.detecter(cible, "backend", "KeyError: 'ZZ_JETON_CLIENT'")

    partage = qualification.requis(cible, "backend", "acces")
    sorties = [
        SortieAdaptateur("data-sql", "data", cible, "SKIP"),
        SortieAdaptateur("qualif-navigateur", "qualif", cible, "SKIP"),
    ]
    qualification.qualifier(sorties, Path(cible), ADAPTATEURS)
    champs = {
        sortie.pan: set(sortie.non_testables[0].champs_requis) if sortie.non_testables else set()
        for sortie in sorties
    }
    revendiques = qualification.proprietaires(ADAPTATEURS)
    qualification.oublier(cible)

    cas = [
        # ROUGE : sans ce temoin, le controle passerait sur un sac vide et ne prouverait rien.
        ("temoin : le domaine partage porte bien FORGE_TESTS_QUALIF_URL",
         "FORGE_TESTS_QUALIF_URL" in partage),
        ("le pan qui la REVENDIQUE la recoit (qualif)",
         "FORGE_TESTS_QUALIF_URL" in champs["qualif"]),
        ("un pan qui ne la revendique pas ne l EMPRUNTE plus (data)",
         "FORGE_TESTS_QUALIF_URL" not in champs["data"]),
        ("le compte de lecture ne fuit pas non plus vers un pan de fichiers (data)",
         not {"FORGE_TESTS_LOGIN", "FORGE_TESTS_PASSWORD"} & champs["data"]),
        # Le filtre ne doit pas SUR-filtrer : une variable du projet audite n a pas de
        # proprietaire declare et doit continuer d atteindre les pans de son domaine.
        ("un champ que nul adaptateur ne revendique atteint toujours le pan (ZZ_JETON_CLIENT)",
         "ZZ_JETON_CLIENT" in champs["data"]),
        ("chaque champ revendique l est par au moins un pan du registre",
         all(pans for pans in revendiques.values())),
    ]
    for libelle, ok in cas:
        echecs += not ok
        print(f"  [{'OK     ' if ok else 'ECHEC  '}] {libelle}")
    detail = " · ".join(
        f"{champ} -> {', '.join(sorted(pans))}" for champ, pans in sorted(revendiques.items())
    )
    print(f"             revendications : {detail}")
    return echecs


def verifier_registre_dette() -> int:
    """Le registre de dette COMMITTÉ dit-il encore la dette du code d aujourd hui ?

    Le registre était régénéré à la main. Régénéré à la main, il n est pas régénéré : la dette
    du jour se lit alors dans un fichier qui décrit le code d avant-hier, et personne ne le
    sait. Le contrôle est donc joué ici, et il ÉCHOUE — il ne signale pas.

    Deux règles de sémantique sont vérifiées avec lui (TF-0004) : l identité d une entrée
    survit à la REFORMULATION de son énoncé, et le statut `ok` — le seul qui prétende à une
    fermeture — exige une `preuve` nommée. Chaque règle porte sa contrepartie rouge : un
    contrôle qu on ne voit jamais échouer ne contrôle rien.
    """
    import json
    import tempfile

    from forge_tests import dette

    echecs = 0
    print("-" * 78)
    print("  TF-0002/TF-0004 — registre de dette : synchronise, et fermetures prouvees")

    ecarts_reels = dette.verifier()
    cas = [(f"le registre committe est SYNCHRONISE avec le code ({len(ecarts_reels)} ecart(s))",
            not ecarts_reels)]
    for ecart in ecarts_reels[:5]:
        print(f"             -> {ecart}")

    with tempfile.TemporaryDirectory() as temporaire:
        copie = Path(temporaire) / "registre.json"
        contenu = json.loads(dette.REGISTRE.read_text(encoding="utf-8"))

        # ROUGE 1 — une entree du code absente du registre doit etre DENONCEE.
        ampute = {**contenu, "dette": contenu["dette"][1:]}
        copie.write_text(
            json.dumps(ampute, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        cas.append(("un registre ampute d une entree est DENONCE", bool(dette.verifier(copie))))

        # ROUGE 2 — `ok` sans preuve : une dette ne se ferme pas parce qu on l a decretee close.
        sans_preuve = json.loads(json.dumps(contenu))
        sans_preuve["dette"][0]["statut"] = "ok"
        sans_preuve["dette"][0].pop("preuve", None)
        copie.write_text(
            json.dumps(sans_preuve, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        motifs = dette.verifier(copie)
        cas.append(("un statut `ok` SANS preuve est refuse",
                    any("SANS preuve" in motif for motif in motifs)))

    # VERT — la meme entree, fermee SUR PREUVE, passe : le controle DISCRIMINE.
    courant = dette.collecter()
    premier = courant[0]
    identite = f"{premier['domaine']}-042"
    ferme = {
        identite: {
            "id": identite, "domaine": premier["domaine"], "enonce": premier["enonce"],
            "statut": "ok", "preuve": "recette : verifier_registre_dette",
        }
    }
    projete = {e["id"]: e for e in dette.projeter(ferme)["dette"]}
    cas.append(("une entree fermee SUR PREUVE garde son `ok` et sa preuve",
                projete.get(identite, {}).get("statut") == "ok"
                and bool(projete.get(identite, {}).get("preuve"))))

    # IDENTITE — l enonce est REFORMULE dans le code : l entree ne doit pas etre remplacee par
    # un couple « resolue + todo neuf ». C est ce couple qui produisait 27 fausses resolutions.
    reformule = {
        identite: {
            "id": identite, "domaine": premier["domaine"],
            "enonce": premier["enonce"] + " (ancienne formulation, mot en plus)",
            "statut": "assume", "note": "note a preserver",
        }
    }
    declarees: list[str] = []
    projete = {e["id"]: e for e in dette.projeter(reformule, declarees)["dette"]}
    garde = projete.get(identite, {})
    cas.append(("un enonce REFORMULE conserve son identifiant, son statut et sa note",
                garde.get("statut") == "assume" and garde.get("note") == "note a preserver"
                and garde.get("enonce") == premier["enonce"]))
    cas.append(("le rapprochement par ressemblance est DECLARE, jamais silencieux",
                bool(declarees)))

    # RETRAIT — un enonce disparu du code SANS preuve n est pas une fermeture.
    orphelin = {
        "labo-001": {
            "id": "labo-001", "domaine": "labo",
            "enonce": "labo : enonce sans aucun equivalent dans le code du depot",
            "statut": "todo",
        }
    }
    projete = {e["id"]: e for e in dette.projeter(orphelin)["dette"]}
    cas.append(("un enonce disparu du code sort `retiree`, jamais `ok`",
                projete.get("labo-001", {}).get("statut") == dette.STATUT_RETIRE))

    for libelle, ok in cas:
        echecs += not ok
        print(f"  [{'OK     ' if ok else 'ECHEC  '}] {libelle}")
    compte = dette.resume()
    print("             registre : " + " · ".join(f"{s}={n}" for s, n in sorted(compte.items())))
    if declarees:
        for ligne in declarees[:3]:
            print(f"             -> {ligne}")
    return echecs


#: TF-2392 — la section unitaire se PARALLÉLISE (un `pytest` par fichier de test) et son délai se
#: règle. Le 09/11/2026, `pytest` lancé en un seul processus avec un délai de 600 s fixé dans le
#: code dépassait ce délai sur ce poste, et la section n'était pas prononcée. Mesuré le 10/11/2026
#: sur ce poste : 1 951 s en un processus.
DELAI_UNITAIRE_DEFAUT_S = 1800
ENV_DELAI_UNITAIRE = "RECETTE_DELAI_UNITAIRE_S"
ENV_PROCESSUS_UNITAIRE = "RECETTE_PROCESSUS_UNITAIRE"
#: Code de sortie de pytest quand AUCUN test n est collecté : un fichier sans test n est pas rouge.
CODE_AUCUN_TEST = 5
_BILAN_PYTEST = re.compile(r"(\d+) (passed|failed|skipped|errors?|xfailed|xpassed|deselected)")


def _reglage_entier(nom: str, defaut: int) -> tuple[int, str]:
    """(valeur retenue, note à dire si le réglage est illisible). Jamais deviné : le défaut
    s'applique et la note le nomme."""
    brut = (os.environ.get(nom) or "").strip()
    if not brut:
        return defaut, ""
    try:
        valeur = int(brut)
    except ValueError:
        valeur = 0
    if valeur <= 0:
        return defaut, f"{nom}={brut!r} illisible (entier positif attendu), défaut {defaut} retenu"
    return valeur, ""


def _jouer_un_fichier(fichier: Path, fin: float) -> dict:
    """Un `pytest` sur UN fichier, borné par ce qui reste du délai global (`fin`, horloge
    monotone). Rend {fichier, code, sortie} ; `delai` = vrai si le fichier a été interrompu,
    `code` = None si le délai global était déjà écoulé avant son lancement."""
    import subprocess

    restant = fin - time.monotonic()
    if restant <= 0:
        return {"fichier": fichier, "code": None, "sortie": "", "delai": True}
    try:
        resultat = subprocess.run(
            [sys.executable, "-m", "pytest", str(fichier.relative_to(RACINE))],
            cwd=RACINE, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=restant,
        )
    except subprocess.TimeoutExpired:
        return {"fichier": fichier, "code": None, "sortie": "", "delai": True}
    except (OSError, subprocess.SubprocessError) as erreur:
        return {
            "fichier": fichier, "code": 1, "delai": False,
            "sortie": f"pytest non lancable : {type(erreur).__name__}: {erreur}",
        }
    return {
        "fichier": fichier, "code": resultat.returncode, "delai": False,
        "sortie": f"{resultat.stdout or ''}\n{resultat.stderr or ''}",
    }


def verifier_suite_unitaire() -> int:
    """La suite unitaire du dépôt, jouée PAR la recette — sinon rien ne la lance.

    Forge Tests n avait pour harnais que cette recette : « un `pytest` à la racine ne collecte
    rien » était l écart déclaré au README. Une suite unitaire qu aucune vérification ne joue
    serait le même écart sous un autre nom — la loi du dépôt vaut d abord pour lui-même. Elle
    est donc une section comme les autres, et son échec fait tomber S-01.

    TF-2392 : un processus `pytest` par fichier de test, `RECETTE_PROCESSUS_UNITAIRE` à la fois
    (défaut : la moitié des cœurs, entre 2 et 8), sous un délai global `RECETTE_DELAI_UNITAIRE_S`
    (défaut 1 800 s). Les fichiers les plus gros partent d abord, pour que le plus long ne parte
    pas le dernier. Un délai dépassé rend `DELAI_DEPASSE`, nomme les fichiers interrompus et le
    réglage ; la section échoue quand même : un délai n est pas un vert (G-2).
    """
    import concurrent.futures

    print("-" * 78)
    print("  TF-0006 — suite unitaire du depot (pytest)")
    delai, note_delai = _reglage_entier(ENV_DELAI_UNITAIRE, DELAI_UNITAIRE_DEFAUT_S)
    parallele, note_processus = _reglage_entier(
        ENV_PROCESSUS_UNITAIRE, max(2, min(8, (os.cpu_count() or 2) // 2))
    )
    for note in (note_delai, note_processus):
        if note:
            print(f"             {note}")
    fichiers = sorted(
        (RACINE / "tests").glob("test_*.py"), key=lambda f: (-f.stat().st_size, f.name)
    )
    if not fichiers:
        print("  [ECHEC  ] pytest : aucun fichier tests/test_*.py à jouer")
        return 1
    debut = time.monotonic()
    fin = debut + delai
    with concurrent.futures.ThreadPoolExecutor(max_workers=parallele) as piscine:
        resultats = list(piscine.map(lambda f: _jouer_un_fichier(f, fin), fichiers))
    duree = time.monotonic() - debut

    interrompus = [r for r in resultats if r["delai"]]
    rouges = [r for r in resultats if not r["delai"] and r["code"] not in (0, CODE_AUCUN_TEST)]
    totaux: dict[str, int] = {}
    for r in resultats:
        lignes_bilan = [ligne for ligne in r["sortie"].splitlines() if " in " in ligne]
        for nombre, statut in _BILAN_PYTEST.findall(lignes_bilan[-1] if lignes_bilan else ""):
            statut = "errors" if statut == "error" else statut
            totaux[statut] = totaux.get(statut, 0) + int(nombre)
    ordre = ("passed", "failed", "errors", "skipped", "xfailed", "xpassed", "deselected")
    bilan = ", ".join(f"{totaux[s]} {s}" for s in ordre if s in totaux) or "aucun bilan lu"
    contexte = f"{len(fichiers)} fichiers, {parallele} processus, {duree:.0f} s"
    ok = not interrompus and not rouges
    print(f"  [{'OK     ' if ok else 'ECHEC  '}] pytest : {bilan} ({contexte})"[:200])
    if interrompus:
        print(
            f"             DELAI_DEPASSE : {len(interrompus)} fichier(s) interrompu(s) ou non "
            f"lancé(s) à {delai} s — ni vert, ni rouge, la section n est pas prononcée. Régler "
            f"{ENV_DELAI_UNITAIRE} (secondes), par exemple {ENV_DELAI_UNITAIRE}={2 * delai}"
        )
        for r in interrompus[:10]:
            print(f"             -> {r['fichier'].name}")
        if len(interrompus) > 10:
            print(f"             -> ... et {len(interrompus) - 10} autre(s)")
    for r in rouges[:5]:
        lignes = [ligne.strip() for ligne in r["sortie"].splitlines() if ligne.strip()]
        print(f"             {r['fichier'].name} : code {r['code']}")
        for ligne in lignes[-15:]:
            print(f"               {ligne}")
    if len(rouges) > 5:
        print(f"             ... et {len(rouges) - 5} autre(s) fichier(s) rouge(s)")
    return 0 if ok else 1


def _resoudre_ruff() -> tuple[list[str], str] | None:
    """Localise ruff : module de l interpréteur courant SI disponible, sinon exécutable du PATH.

    L appel figé `sys.executable -m ruff` supposait ruff installé dans l interpréteur qui joue
    la recette. Lancée hors du venv canonique (`python recette/verifier_corpus.py` d un poste),
    la section sortait « ruff : aucune sortie » — un ÉCHEC dont le motif réel (l outil n est pas
    là) restait tu, indiscernable d un ruff cassé, sur un dépôt par ailleurs propre. La
    résolution est donc explicite, et son origine est AFFICHÉE au verdict.
    """
    import importlib.util
    import shutil

    if importlib.util.find_spec("ruff") is not None:
        return [sys.executable, "-m", "ruff"], "module de l interpreteur"
    executable = shutil.which("ruff")
    if executable:
        return [executable], f"executable du PATH : {executable}"
    return None


#: La déclaration de ruff dans `pyproject.toml`, quelle que soit sa contrainte.
_DECLARATION_RUFF = re.compile(r'"ruff(?P<contrainte>[^"]*)"')


def epinglage_ruff(pyproject: str) -> tuple[str | None, str]:
    """(version ÉPINGLÉE, déclaration lue) — TF-0785.

    `None` en première place veut dire : la déclaration n épingle PAS. Un plancher (`>=0.5`),
    une compatibilité (`~=0.5`) ou un nom nu laissent la version au poste, et le verdict de la
    section `lint` avec elle.

    LE FAIT PAYÉ (02/09/2026). Le même arbre rendait **115 constats sous ruff 0.5.7 et 100 sous
    0.16.1** — 17 `UP038` disparus parce que la règle a été retirée en amont, 2 `UP031` apparus.
    Aucun octet du dépôt n avait bougé. Un garde-fou dont la référence dérive ne mesure plus le
    dépôt : il mesure le poste, et son « NON TENU » n apprend rien à personne.

    La déclaration absente est traitée comme une non-épingle, et non comme une absence d avis :
    ruff est dans le groupe `dev` par construction (la recette le joue), un `pyproject` qui ne
    le nomme pas est un `pyproject` qui a perdu sa dépendance.
    """
    trouve = _DECLARATION_RUFF.search(pyproject)
    if trouve is None:
        return None, "(aucune déclaration `ruff` dans pyproject.toml)"
    declaration = f"ruff{trouve.group('contrainte')}"
    contrainte = trouve.group("contrainte").strip()
    if contrainte.startswith("==") and contrainte[2:].strip():
        return contrainte[2:].strip(), declaration
    return None, declaration


def _version_ruff(commande: list[str]) -> str | None:
    """La version que la recette VIENT de jouer, lue à l outil lui-même. `None` = illisible."""
    import subprocess

    try:
        issue = subprocess.run(
            [*commande, "--version"], cwd=RACINE, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    sortie = (issue.stdout or "").strip()
    trouve = re.search(r"(\d+\.\d+\.\d+\S*)", sortie)
    return trouve.group(1) if trouve else None


#: La commande qui joue la recette sous le ruff ÉPINGLÉ : `uv` lit `uv.lock` et installe la version.
COMMANDE_RECETTE_UV = "uv run python recette/verifier_corpus.py"


def ecart_version_ruff(jouee: str, epinglee: str, origine: str) -> list[str]:
    """Lignes du verdict quand le ruff joué n est pas celui que le dépôt épingle — TF-2060.

    Le refus reste entier (S-01 n est pas assoupli) : un autre ruff est un autre outil. Mais la
    cause se lit : la version vient du LANCEUR de la recette (l interpréteur ou le PATH du poste),
    jamais du dépôt, et la commande qui la corrige est donnée. Mesuré le 02/11/2026 : ruff 0.15.21
    sur le poste pour 0.16.1 épinglé, recette lancée hors `uv`.
    """
    return [
        f"  [ECHEC  ] ruff joue {jouee} alors que le depot epingle {epinglee} : le verdict",
        "             porterait sur un outil qui n est pas celui du depot.",
        f"             Cette version vient du LANCEUR de la recette ({origine}), pas du depot.",
        f"             Commande a jouer : `{COMMANDE_RECETTE_UV}` — uv installe ruff=={epinglee}",
        "             d apres uv.lock, quelle que soit la version du poste (a defaut : `uv sync`).",
    ]


def verifier_lint() -> int:
    """Le linter du dépôt, joué PAR la recette — TF-0226.

    Même raison que la suite unitaire ci-dessus, et le constat qui l a imposée est du même
    genre : `ruff` était configuré dans `pyproject.toml`, rendait 21 erreurs, et aucun des
    pas de cette recette ne l appelait. Un linter que rien ne joue n est pas un garde-fou,
    c est une décoration — la même classe de défaut qu une consigne citée par aucun run.

    Le pas est armé APRÈS avoir soldé les 21 : un pas qui naît rouge est un pas qu on
    désarme au premier run pressé, et il aurait valu mieux ne pas l écrire.

    Le périmètre suit celui de la configuration : le code, les tests, et la recette
    elle-même — s en exclure serait juger les autres sans se juger soi.

    Un ruff INTROUVABLE (ni module, ni PATH) se DIT avec son motif et reste un ÉCHEC :
    « outil absent » n est jamais « dépôt propre » — c est la loi 3, l oubli n existe pas.

    TF-0785 : la section DIT la version qu elle a jouée, et REFUSE une déclaration non
    épinglée. Un verdict rendu par un outil dont la version flotte n est pas reproductible —
    même classe que les oracles du socle en section `dashboard` (TF-0786), et que la règle de
    fraîcheur R-19 pour les forges. La version jouée doit AUSSI être celle qui est épinglée :
    un `uv.lock` périmé, un venv du poste, et le dépôt se juge sur un autre outil que le sien.
    """
    import subprocess

    print("-" * 78)
    print("  TF-0226 — linter du depot (ruff)")
    resolution = _resoudre_ruff()
    if resolution is None:
        # DÉCLARÉ, jamais silencieux ni confondu avec un contrôle vert : l outil est ABSENT.
        print("  [ECHEC  ] ruff INTROUVABLE : ni module de l interpreteur courant "
              f"({sys.executable}), ni executable `ruff` sur le PATH.")
        print("             Un linter absent du poste n est pas un depot propre — le controle")
        print("             n a PAS eu lieu. Pour l installer : `uv sync` (groupe dev), ou")
        print("             rejouer la recette via `uv run python recette/verifier_corpus.py`.")
        return 1
    commande, origine = resolution
    # TF-0785 — CONSIGNÉ au rapport avant tout constat : sans la version, deux exécutions de
    # cette section ne se comparent pas, et « 100 constats » ne dit pas de quoi il s agit.
    jouee = _version_ruff(commande)
    try:
        declare = (RACINE / "pyproject.toml").read_text(encoding="utf-8")
    except OSError as erreur:
        declare = ""
        print(f"  [ECHEC  ] pyproject.toml illisible ({erreur}) — l epinglage n est pas verifiable")
    epinglee, declaration = epinglage_ruff(declare)
    print(f"  [CONSIGNE] ruff joue : {jouee or 'version illisible'} ({origine}) "
          f"· declare : {declaration}")
    echecs_epinglage = 0
    if epinglee is None:
        echecs_epinglage += 1
        print("  [ECHEC  ] ruff n est pas EPINGLE : la declaration laisse la version au poste.")
        print("             Le meme arbre a rendu 115 constats sous 0.5.7 et 100 sous 0.16.1 —")
        print("             17 UP038 retires en amont, 2 UP031 apparus, zero octet change ici.")
        print("             Epingler `ruff==<version>` dans pyproject.toml, puis `uv lock`.")
    elif jouee and jouee != epinglee:
        echecs_epinglage += 1
        for ligne in ecart_version_ruff(jouee, epinglee, origine):
            print(ligne)
    try:
        resultat = subprocess.run(
            [*commande, "check", "forge_tests", "tests", "recette",
             "--output-format", "concise"],
            cwd=RACINE,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError) as erreur:
        # DÉCLARÉ, jamais silencieux : un linter absent du poste n est pas un dépôt propre.
        print(f"  [ECHEC  ] ruff non lancable ({origine}) : {type(erreur).__name__}: {erreur}")
        return 1
    lignes = [ligne.strip() for ligne in resultat.stdout.splitlines() if ligne.strip()]
    ok = resultat.returncode == 0
    resume = (lignes[-1] if lignes else "aucune sortie")[:80]
    print(f"  [{'OK     ' if ok else 'ECHEC  '}] ruff {jouee or '?'} ({origine}) : {resume}")
    if not ok:
        for ligne in lignes[:15]:
            print(f"             {ligne}")
        if resultat.stderr.strip():
            print(f"             stderr : {resultat.stderr.strip().splitlines()[0][:80]}")
    return (0 if ok else 1) + echecs_epinglage


def verifier_lecture_sql() -> int:
    """Nombre de cas de lecture SQL en echec. Zero attendu."""
    from forge_tests.sql import decouper

    echecs = 0
    print("-" * 78)
    print("  RT-8 — lecture SQL : filtrer AVANT de decouper")
    for libelle, source, attendu in LECTURE_SQL:
        obtenu = decouper(source)
        ok = obtenu == attendu
        echecs += not ok
        print(f"  [{'OK     ' if ok else 'ECHEC  '}] {libelle}")
        if not ok:
            print(f"             attendu {attendu}")
            print(f"             obtenu  {obtenu}")
    return echecs


def _findings(
    rapport: dict, prefixes: tuple[str, ...], classes: tuple[str, ...] = ()
) -> list[dict]:
    """Les findings qui prouvent CETTE entrée du corpus — préfixe d identifiant ET classe.

    TF-0310 : le préfixe seul débordait. `interface:` (H-13, affordances inertes) appariait aussi
    `interface:ecart-servi:` (H-20), et `migration:` (H-05, migrations ni inversées ni rejouées)
    appariait aussi le `migration:<nom>:retour` de classe `divergence`. Une entrée pouvait donc
    sortir [DETECTE] sur le défaut d une AUTRE : un corpus qui mesure moins que ce qu il affiche,
    et le jour où le défaut propre à l entrée disparaît, personne ne l apprend.

    La classe est le discriminant naturel : c est elle que l adaptateur pose pour dire DE QUOI il
    parle, et deux défauts distincts n en partagent pas une par accident. `classes` vide est
    refusé par `test_tf_0310_appariement_par_classe.py` — un défaut sans classe déclarée
    rouvrirait le trou en silence.
    """
    return [
        f
        for f in rapport["findings"]
        if f["id"].startswith(prefixes) and (not classes or f.get("classe") in classes)
    ]


# --- Mandats 1 a 4 : cahiers derives, jeux synthetiques, dashboard, actions -------------------
JOUR_RECETTE = datetime.date(2026, 8, 7)


def _rapport_sur_pieces() -> dict:
    """Rapport de laboratoire exercant CHAQUE classe de finding, plus les deux causes d inaction.

    Aucun banc ne peut le produire : il faudrait un projet a la fois mal configure, sans
    adaptateur pour un pan, et porteur des onze classes de defaut. Le construire ici est le
    seul moyen de verifier la classification TERNAIRE sur toute son etendue — et notamment la
    branche `forge`, qui ne se declenche que sur une classe que la forge ne sait pas classer.
    """
    from forge_tests.actions import classifier

    classes = [
        ("element-non-exerce", "api", "code:GET /api/x=401"),
        ("element-non-exerce", "batch", "branche:batch.py:42"),
        ("element-non-exerce", "data", "contrainte:c_unique"),
        ("seuil-non-tenu", "api", "seuil:api"),
        ("mutant-survivant", "back", "mutant:app/calcul.py:12:+->-"),
        ("module-non-exerce", "back", "module-non-exerce:app/recherche.py"),
        ("affordance-inerte", "interface", "interface:ui/page.html:13:button"),
        ("affordance-sans-effet", "qualif", "qualif:effet:/:3:button"),
        ("divergence", "api", "divergence:code:GET /api/x=500"),
        ("route-en-defaut", "qualif", "qualif:route:/panne"),
        ("securite", "securite", "securite:app/main.py:8"),
        ("accessibilite", "accessibilite", "a11y:/inscription"),
        ("regression-visuelle", "visuel", "visuel:/accueil"),
        ("sonde-muette", "api", "sonde-muette:api"),
        # Classe INCONNUE du classifieur : elle doit produire un defaut d AUDITEUR nomme,
        # jamais un finding sans suite.
        ("classe-inventee-demain", "api", "futur:quelque-chose"),
    ]
    findings = [
        {
            "id": identifiant,
            "classe": classe,
            "pan": pan,
            "localisation": "labo",
            "message": f"constat mesure sur {identifiant}",
            "severite": "bloquant",
            "risque": 20 + rang,
        }
        for rang, (classe, pan, identifiant) in enumerate(classes)
    ]
    non_testables = [
        {
            "element": "pan:qualif",
            "champs_requis": ["FORGE_TESTS_QUALIF_URL"],
            "pan": "qualif",
            "motif": "qualif : non exercable sans configuration (constate)",
        }
    ]
    pans_non_couverts = [
        {"pan": "qualif", "motif": "instance non servie", "pour_couvrir": "servir l instance"},
        {"pan": "visuel", "motif": "adaptateur absent", "pour_couvrir": "ecrire l adaptateur"},
    ]
    return {
        "verdict": "PARTIEL",
        "adaptateurs": [],
        "couverture_par_pan": {
            "api": {
                "inventorie": 3, "exerce": 2, "ratio": 0.6667, "seuil": 1.0,
                "elements_exerces": ["code:GET /api/x=200", "endpoint:GET /api/x"],
                "elements_non_exerces": ["code:GET /api/x=401"],
            }
        },
        "mutation": {},
        "seuils": {
            "couverture_surface_api": {
                "valeur": 1.0, "severite": "bloquant", "porte_sur": "endpoints x codes",
                "justification": "exhaustivite de surface",
            }
        },
        "modules": [{"module": "app/calcul.py", "exerce": True, "mute": True}],
        "pans_non_couverts": pans_non_couverts,
        "motifs_non_couverture": {},
        "bandes_de_risque": {"critique": 0, "standard": len(findings), "differe": 0, "non_cote": 0},
        "findings": findings,
        "non_testables": non_testables,
        "non_juge": [],
        "actions": classifier(findings, non_testables, pans_non_couverts),
    }


def verifier_actions() -> int:
    """Mandat 2 — la classification TERNAIRE vit au RAPPORT, et n oublie aucun finding."""
    from forge_tests.actions import CATEGORIES, ETAPES, repartition

    echecs = 0
    print("-" * 78)
    print("  M2 — actions[] : une suite classee pour chaque constat, au rapport JSON")

    labo = _rapport_sur_pieces()
    actions = labo["actions"]
    compte = repartition(actions)
    refs = [a["finding_ref"] for a in actions]

    manquants = [
        f"{f['pan']}/{f['id']}"
        for f in labo["findings"]
        if f"{f['pan']}/{f['id']}" not in refs
    ]
    inconnue = [
        a for a in actions if a["finding_ref"] == "api/futur:quelque-chose"
    ]
    cas = [
        ("chaque finding porte exactement une action", not manquants
         and len([r for r in refs if not r.startswith(("non-testable:", "pan-non-couvert:"))])
         == len(labo["findings"])),
        ("au moins une action par CATEGORIE",
         all(compte["par_categorie"][c] >= 1 for c in CATEGORIES)),
        ("au moins une action par ETAPE CIBLE",
         all(compte["par_etape"][e] >= 1 for e in ETAPES)),
        ("une classe de finding inconnue sort un DEFAUT D AUDITEUR (etape `forge`)",
         bool(inconnue) and inconnue[0]["etape_cible"] == "forge"),
        ("la configuration absente est `manuelle_utilisateur` / `mep-config`",
         any(a["categorie"] == "manuelle_utilisateur" and a["etape_cible"] == "mep-config"
             for a in actions if a["finding_ref"].startswith("non-testable:"))),
        ("un pan sans adaptateur est un defaut de la FORGE, pas de l exploitant",
         any(a["etape_cible"] == "forge" for a in actions
             if a["finding_ref"] == "pan-non-couvert:visuel")),
        ("aucune categorie hors vocabulaire",
         all(a["categorie"] in CATEGORIES for a in actions)),
        ("aucune etape hors vocabulaire", all(a["etape_cible"] in ETAPES for a in actions)),
        ("toute action porte un attendu non vide",
         all(str(a.get("attendu") or "").strip() for a in actions)),
    ]
    for libelle, ok in cas:
        echecs += not ok
        print(f"  [{'OK     ' if ok else 'ECHEC  '}] {libelle}")
    print(
        "             repartition — "
        + " · ".join(f"{c}={compte['par_categorie'][c]}" for c in CATEGORIES)
    )
    detail = " · ".join(f"{e}={compte['par_etape'][e]}" for e in ETAPES)
    print("             etapes     — " + detail)
    return echecs


def verifier_jeux_de_donnees() -> int:
    """Mandat 1 — le garde-fou des jeux de donnees REFUSE, il ne signale pas."""
    from forge_tests.livrables import jeux

    echecs = 0
    print("-" * 78)
    print("  M1 — jeux de donnees : synthetiques, et prouves tels AVANT ecriture")

    os.environ["ZZ_CLE_API_PROJET"] = "valeur-de-production-a-ne-jamais-recopier"
    try:
        cas = []
        propre = jeux.construire(
            [
                {
                    "code": "T2", "famille": "technique",
                    "sous_chapitres": [{"libelle": "table t", "elements": [{"id": "table:t"}]}],
                }
            ],
            "Produit",
        )
        try:
            jeux.verifier(propre, None)
            cas.append(("un jeu genere par la forge passe le garde-fou", True))
        except jeux.DonneeNonSynthetique as refus:
            cas.append((f"un jeu genere par la forge passe le garde-fou ({refus})", False))

        for libelle, charge in (
            ("un courriel d un domaine REEL est refuse", {"a": "jean.dupont@asdpatrimoine.fr"}),
            ("une cle d API est refusee", {"a": "sk-live-0123456789abcdefghij"}),
            ("un jeton JWT est refuse", {"a": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.zz"}),
            ("une empreinte hexadecimale longue est refusee", {"a": "a" * 40}),
            ("une URL a identifiants est refusee", {"a": "postgres://u:motdepasse@h/db"}),
        ):
            refuse = False
            try:
                jeux.verifier(charge, None)
            except jeux.DonneeNonSynthetique:
                refuse = True
            cas.append((libelle, refuse))

        refuse = False
        try:
            jeux.verifier({"a": "extrait : valeur-de-production-a-ne-jamais-recopier"}, None)
        except jeux.DonneeNonSynthetique:
            refuse = True
        cas.append(("une valeur de configuration du projet audite est refusee", refuse))

        # Le courriel synthetique, lui, doit passer : un garde-fou qui refuse tout ne garde rien.
        passe = True
        try:
            jeux.verifier({"a": f"alix.martel@{jeux.DOMAINE}"}, None)
        except jeux.DonneeNonSynthetique:
            passe = False
        cas.append(("un courriel du domaine reserve passe (le garde-fou DISCRIMINE)", passe))
    finally:
        del os.environ["ZZ_CLE_API_PROJET"]

    for libelle, ok in cas:
        echecs += not ok
        print(f"  [{'OK     ' if ok else 'ECHEC  '}] {libelle}")
    return echecs


def verifier_cahiers(rouge: dict) -> int:
    """Mandat 1 — exhaustivite opposable, sceau qui trahit l edition, deux runs identiques."""
    import tempfile

    from forge_tests.adaptateurs import REGISTRE as ADAPTATEURS
    from forge_tests.livrables import produire
    from forge_tests.livrables import surface as surface_mod
    from forge_tests.livrables.nommage import empreinte, verifier_sceau

    echecs = 0
    print("-" * 78)
    print("  M1 — cahiers derives : exhaustivite, sceau, determinisme")

    cas: list[tuple[str, bool]] = []
    with tempfile.TemporaryDirectory() as t1, tempfile.TemporaryDirectory() as t2:
        premiers = produire(rouge, ROUGE, Path(t1), jour=JOUR_RECETTE, rapport_nom="rouge.json")
        seconds = produire(rouge, ROUGE, Path(t2), jour=JOUR_RECETTE, rapport_nom="rouge.json")

        # 1. Determinisme : deux productions du MEME rapport donnent le MEME octet.
        for nature in ("fonctionnel", "technique", "jeu", "dashboard"):
            identique = (
                empreinte(premiers[nature].read_bytes()) == empreinte(seconds[nature].read_bytes())
            )
            cas.append((f"deux runs produisent un {nature} identique (sha256)", identique))

        # 2. Le sceau atteste le corps, et TRAHIT une edition manuelle.
        for nature in ("fonctionnel", "technique"):
            texte = premiers[nature].read_text(encoding="utf-8")
            intact, motif = verifier_sceau(texte)
            cas.append((f"le cahier {nature} est scelle et intact ({motif[:40]}…)", intact))
            altere, _ = verifier_sceau(texte.replace("au moins un cas", "au moins deux cas", 1))
            cas.append((f"une edition manuelle du cahier {nature} est TRAHIE par le sceau",
                        not altere))
        cas.append(("un document sans sceau n est pas repute intact",
                    not verifier_sceau("# cahier ecrit a la main")[0]))

        # 3. Exhaustivite opposable : chaque element du rapport porte un cas OU est declare.
        fonctionnel = premiers["fonctionnel"].read_text(encoding="utf-8")
        technique = premiers["technique"].read_text(encoding="utf-8")
        ensemble = fonctionnel + technique
        inventaire = surface_mod.inventaire(rouge)
        absents = [
            element["id"]
            for elements in inventaire.values()
            for element in elements
            if element["id"] not in ensemble
        ]
        cas.append(
            (f"chaque element inventorie figure au cahier ({len(absents)} absent(s))", not absents)
        )
        if absents:
            print(f"             absents : {', '.join(absents[:5])}")

        # 4. Chapitres DERIVES : autant de chapitres que le registre en declare, pas un de moins.
        attendus = {c["code"] for c in surface_mod.chapitres(ADAPTATEURS)}
        vus = {code for code in attendus if f"## {code} — " in ensemble}
        cas.append((f"les {len(attendus)} chapitres derives du registre sont tous presents",
                    vus == attendus))

    # 5. ROUGE — un element NON COUVERT doit etre NOMME, avec sa raison. Sur un rapport ou tout
    #    est mesurable, le mecanisme ne se declenche pas : on l exerce sur pieces.
    labo = _rapport_sur_pieces()
    with tempfile.TemporaryDirectory() as t3:
        chemins = produire(labo, ROUGE, Path(t3), jour=JOUR_RECETTE, rapport_nom="labo.json")
        texte = chemins["fonctionnel"].read_text(encoding="utf-8")
        cas.append(("un element non testable est NOMME en « non couvert »",
                    "pan:qualif" in texte and "NON COUVERTS" in texte))
        cas.append(("sa raison cite le champ a fournir",
                    "FORGE_TESTS_QUALIF_URL" in texte))
        cas.append(("un pan sans adaptateur sort GRISE avec son chemin de couverture",
                    "ecrire l adaptateur" in texte or "ecrire l adaptateur" in
                    chemins["technique"].read_text(encoding="utf-8")))

    # 6. G-1 — deposer les livrables DANS le projet audite est refuse avant toute ecriture.
    from forge_tests.livrables import DepotInterdit

    refuse = False
    try:
        produire(labo, ROUGE, ROUGE / "propositions", jour=JOUR_RECETTE)
    except DepotInterdit:
        refuse = True
    cas.append(("G-1 : un depot DANS le projet audite est refuse", refuse))
    cas.append(("G-1 : rien n a ete ecrit dans le projet",
                not (ROUGE / "propositions").exists()))

    for libelle, ok in cas:
        echecs += not ok
        print(f"  [{'OK     ' if ok else 'ECHEC  '}] {libelle}")
    return echecs


#: Les oracles de rendu du socle, tels que la recette les joue : la copie INSTALLÉE sur le
#: poste, pas une copie versionnée ici. C est précisément ce qui rend leur identité nécessaire.
SCRIPTS_SOCLE = Path.home() / ".claude" / "skills" / "digit-ai-page-html" / "scripts"

#: Le journal d une exécution à l autre : la seule mémoire dont la recette dispose pour dire si
#: deux rapports sont comparables. Ignoré par git (comme le gabarit de TF-0601) — versionné, il
#: rendrait l arbre instable sous son propre contrôle TF-0294.
JOURNAL_ORACLES = RACINE / "recette" / ".empreintes-oracles.json"


def empreinte_oracles_socle(scripts: Path | None = None) -> dict:
    """L IDENTITÉ des oracles de rendu que la recette vient de jouer — TF-0786.

    LE FAIT PAYÉ (02/09/2026). La section `dashboard` joue `check_html.py` et `render_page.py`
    depuis `~/.claude/skills/digit-ai-page-html/scripts/` : la copie INSTALLÉE, qu un autre
    chantier a mise à jour PENDANT la session. L empreinte des règles est passée de
    `4b9b6179fb57` à `c16177d42a88` (31 → 36 règles, 14 → 18 familles de rendu) et la section
    est passée de verte à rouge sans qu un octet du dépôt ne bouge. Un verdict qui dépend d un
    oracle non épinglé n est pas reproductible — même classe que la dérive de ruff (TF-0785).

    Ce que cette fonction rend n est donc pas un contrôle mais une CONSIGNE : l identité de ce
    qui a jugé, à mettre au rapport. Un oracle absent est nommé absent — jamais confondu avec
    un oracle vert, jamais confondu non plus avec un oracle d une autre version.
    """
    import hashlib
    import json
    import subprocess

    base = scripts or SCRIPTS_SOCLE
    identite: dict = {}
    for nom, drapeau in (("check_html.py", "--version-regles"), ("render_page.py", "--familles")):
        cle = nom.removesuffix(".py")
        oracle = base / nom
        if not oracle.exists():
            identite[cle] = {"absent": f"{oracle} — oracle non installe sur ce poste"}
            continue
        try:
            issue = subprocess.run(
                [sys.executable, str(oracle), drapeau], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=120,
            )
            publie = json.loads(issue.stdout)
        except (OSError, subprocess.SubprocessError, ValueError) as erreur:
            identite[cle] = {"absent": f"{drapeau} illisible : {type(erreur).__name__}: {erreur}"}
            continue
        if "empreinte" in publie:
            # `check_html.py` publie SON empreinte : on la recopie plutôt que d en dériver une
            # autre — deux empreintes du même objet finiraient par diverger.
            identite[cle] = {"empreinte": publie["empreinte"],
                             "regles": publie.get("nombre", len(publie.get("regles") or []))}
        else:
            # `render_page.py` publie sa table de familles sans empreinte : on la dérive de la
            # table elle-même, canonisée — une famille ajoutée, retirée ou changée de sévérité
            # change l empreinte, et c est exactement ce qu on veut détecter.
            familles = publie.get("familles") or {}
            canonique = json.dumps(familles, ensure_ascii=False, sort_keys=True)
            identite[cle] = {
                "empreinte": hashlib.sha256(canonique.encode("utf-8")).hexdigest()[:12],
                "familles": len(familles),
            }
    canonique = json.dumps(identite, ensure_ascii=False, sort_keys=True)
    identite["empreinte"] = hashlib.sha256(canonique.encode("utf-8")).hexdigest()[:12]
    return identite


def lignes_empreinte_oracles(identite: dict) -> list[str]:
    """Ce que le rapport ÉCRIT de cette identité. Un rapport sans elle n est pas comparable."""
    lignes = [f"  [CONSIGNE] oracles du socle joues — empreinte d ensemble {identite['empreinte']}"]
    for cle in ("check_html", "render_page"):
        detail = identite.get(cle) or {"absent": "non interroge"}
        if "absent" in detail:
            lignes.append(f"             {cle} : ABSENT — {detail['absent']}")
        else:
            compte = detail.get("regles", detail.get("familles"))
            unite = "regles" if "regles" in detail else "familles"
            lignes.append(
                f"             {cle} : empreinte {detail['empreinte']} ({compte} {unite})"
            )
    return lignes


def comparabilite(precedent: dict | None, courant: dict) -> tuple[bool, list[str]]:
    """Deux rapports sont-ils comparables ? (verdict, ce que le rapport en DIT) — TF-0786.

    La règle tient en une phrase : deux rapports rendus par des oracles d empreintes
    différentes ne se comparent pas, et le taire ferait lire « régression » là où il n y a
    qu une montée de version du socle. Ce n est pas un ÉCHEC de la recette — la section reste
    jugée sur ses propres constats ; c est une DÉCLARATION, et son absence serait le défaut.

    Aucun rapport antérieur : comparable par défaut ne veut rien dire, alors on le DIT aussi.
    """
    if not precedent:
        return True, ["  [CONSIGNE] aucun rapport anterieur sur ce poste : rien a comparer "
                      "(l empreinte ci-dessus devient la reference)"]
    if precedent.get("empreinte") == courant.get("empreinte"):
        return True, [f"  [CONSIGNE] meme empreinte d oracles qu au rapport precedent "
                      f"({courant['empreinte']}) : les deux rapports SONT comparables"]
    lignes = [
        "  [CONSIGNE] RAPPORTS NON COMPARABLES : les oracles du socle ont change entre les deux",
        f"             executions ({precedent.get('empreinte')} -> {courant.get('empreinte')}). "
        "Un ecart de",
        "             verdict entre ces deux rapports n est PAS forcement une regression du "
        "depot.",
    ]
    for cle in ("check_html", "render_page"):
        avant, apres = (precedent.get(cle) or {}), (courant.get(cle) or {})
        if avant != apres:
            lignes.append(
                f"             {cle} : {avant.get('empreinte', avant.get('absent', '?'))} -> "
                f"{apres.get('empreinte', apres.get('absent', '?'))}"
            )
    return False, lignes


def lire_journal_oracles(chemin: Path | None = None) -> dict | None:
    """L identite consignee au run precedent. `None` = aucun run precedent LISIBLE."""
    import json

    cible = chemin or JOURNAL_ORACLES
    try:
        return json.loads(cible.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def ecrire_journal_oracles(identite: dict, chemin: Path | None = None) -> None:
    """Consigne l identite courante pour le run suivant. Un echec d ecriture ne casse rien."""
    import json

    cible = chemin or JOURNAL_ORACLES
    with contextlib.suppress(OSError):
        cible.write_text(
            json.dumps(identite, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8", newline="\n",
        )


def verifier_dashboard(rouge: dict) -> int:
    """Mandat 2 — totaux strictement egaux au rapport, zero secret, charte PASS."""
    import subprocess
    import tempfile

    from forge_tests.livrables import dashboard as dash
    from forge_tests.livrables import produire

    echecs = 0
    print("-" * 78)
    print("  M2 — dashboard : totaux exacts, zero reseau, zero secret, charte PASS")

    # TF-0786 — CONSIGNÉ AVANT le premier constat : le rapport dit PAR QUOI il a été jugé, et
    # dit s il se compare au précédent. Sans cette ligne, deux rapports de cette section se
    # lisent comme deux mesures du même objet ; ils peuvent être deux mesures d objets
    # différents, et c est ce qui s est produit le 02/09.
    identite = empreinte_oracles_socle()
    for ligne in lignes_empreinte_oracles(identite):
        print(ligne)
    _, dit = comparabilite(lire_journal_oracles(), identite)
    for ligne in dit:
        print(ligne)
    ecrire_journal_oracles(identite)

    cas: list[tuple[str, bool]] = []
    prealables_du_rouge = prealables_absents({"rouge": rouge}).get("rouge", {})
    with tempfile.TemporaryDirectory() as temporaire:
        chemins = produire(rouge, ROUGE, Path(temporaire), jour=JOUR_RECETTE, rapport_nom="r.json")
        page = chemins["dashboard"].read_text(encoding="utf-8")

        cas.append(("les totaux affiches sont EGAUX au rapport", not dash.controler(page, rouge)))

        # Le controle doit DISCRIMINER : on fausse un total, il doit le voir.
        attendus = dash.totaux(rouge)
        faux = page.replace(
            f'data-total="echecs">{attendus["echecs"]}<',
            f'data-total="echecs">{attendus["echecs"] - 1}<',
            1,
        )
        ecarts = dash.controler(faux, rouge)
        cas.append((f"un total VOLONTAIREMENT faux est detecte ({(ecarts or ['—'])[0][:52]}…)",
                    bool(ecarts)))
        manque = page.replace('data-total="non_joues"', 'data-total="autrechose"', 1)
        cas.append(("un total RETIRE de la page est detecte", bool(dash.controler(manque, rouge))))

        # Zero reseau : aucune ressource DISTANTE. Le controle porte sur ce qui declenche une
        # requete (href, src, @import, url()), pas sur la presence du texte « http » — l URL de
        # l instance auditee figure legitimement dans les constats du pan qualif, et l interdire
        # reviendrait a censurer le sujet meme de l audit.
        for interdit in ('href="http', "href='http", 'src="', "src='", "@import", "url(http",
                         "<script src", "fetch(", "XMLHttpRequest"):
            cas.append((f"aucune ressource distante — « {interdit} » absent",
                        interdit not in page))
        # Favicon-lettre (13/08) : un <link rel="icon" href="data:…"> ne charge RIEN — le
        # littéral « <link » n'est plus banni en bloc, chaque <link> est jugé : seul l'icône
        # en data: URI est licite, tout autre <link (stylesheet, preconnect…) reste interdit.
        liens = re.findall(r"<link\b[^>]*>", page)
        cas.append(("aucun <link> autre que le favicon data: (contrôle affiné, pas affaibli)",
                    all('rel="icon"' in lien and 'href="data:' in lien for lien in liens)
                    and len(liens) == 1))
        cas.append(("un repli systeme est declare pour chaque police",
                    "system-ui" in page and "Syne" not in page))
        # Contrat de themes TF-0153 (mandat humain du 13/08) : un livrable d audit s ouvre
        # CLAIR chez tous ses lecteurs — l auto-sombre herite de l OS est retire (c est lui
        # qui a valu le retour humain), le sombre reste un CHOIX persiste. L assertion
        # inverse donc l ancienne exigence, elle ne l affaiblit pas : trois controles au
        # lieu d un.
        cas.append(("themes TF-0153 : clair par defaut STRICT (pas d auto-sombre OS)",
                    "prefers-color-scheme: dark" not in page))
        cas.append(("themes TF-0153 : palette sombre portee, au choix du lecteur",
                    # TF-2101 : l attribut est « dark » (R-30, oracle-bascule B-T4) ; le contrôle
                    # reste le même, sur la même palette, avec la valeur que l oracle lit.
                    ':root[data-theme="dark"]' in page))
        cas.append(("themes TF-0153 : bascule presente et persistee",
                    "bascule-theme" in page and "localStorage" in page))
        cas.append(("les six onglets sont presents",
                    all(f'data-cible="{o}"' in page for o in
                        ("synthese", "fonctionnels", "techniques", "echecs", "non-joues",
                         "actions"))))

        # Charte et rendu Digit-AI, par les DEUX oracles du skill s ils sont installes. Le
        # premier lit le source (charte, a11y, print) ; le second RESSORT la page dans un vrai
        # navigateur a trois largeurs et mesure debordements, contrastes et chevauchements.
        # Aucun des deux ne remplace l autre : `check_html` a longtemps sorti PASS sur une page
        # dont les pastilles etaient a 3,07:1 de contraste — un statut illisible, donc un statut
        # qu on ne lit pas. Absent l oracle, la non-mesure est DECLAREE, pas contournee.
        scripts = SCRIPTS_SOCLE
        for nom, arguments in (
            ("check_html.py", []),
            ("render_page.py", ["--widths", "1280,768,390"]),
        ):
            oracle = scripts / nom
            if not oracle.exists():
                print(f"             [DECLARE] oracle absent ({oracle}) — non joue")
                continue
            issue = subprocess.run(
                [sys.executable, str(oracle), str(chemins["dashboard"]), *arguments],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            jugement = jugement_de_forme(issue.returncode, prealables_du_rouge)
            if jugement == "PREREQUIS_ABSENT":
                # TF-2467 : ni PASS ni FAIL. Le rapport dont la page dérive n'a pas été mesuré en
                # entier ; la page sera rejugée sur un arbre prêt. La sortie de l'oracle reste
                # imprimée : suspendre le jugement ne revient pas à le taire.
                print(
                    f"  [PRÉREQUIS ABSENT] {nom} : code {issue.returncode} NON PRONONCÉ — la page "
                    f"dérive d'un rapport dont {len(prealables_du_rouge)} pan(s) n'ont pas été "
                    "mesurés (préalable d'environnement absent)"
                )
                print((issue.stdout or "")[-1200:])
                continue
            cas.append((f"{nom} : PASS (code {issue.returncode})", jugement == "PASS"))
            if jugement != "PASS":
                print((issue.stdout or "")[-1200:])

    # Zero secret : une valeur d environnement sensible qui se retrouverait dans la page.
    os.environ["ZZ_JETON_DASHBOARD"] = "jeton-tres-secret-1234"
    try:
        pollue = {
            **rouge,
            "findings": [
                {
                    "id": "x", "classe": "securite", "pan": "securite", "localisation": "l",
                    "message": "fuite : jeton-tres-secret-1234", "severite": "bloquant",
                    "risque": 1,
                }
            ],
        }
        contexte = {
            "produit": "P", "date": "2026-08-07", "verdict": "FAIL", "rapport_nom": "r.json",
            "rapport_sha": "0" * 64,
        }
        vue = dash.construire(pollue, contexte, [])
        leve = False
        try:
            dash.verifier_absence_de_secrets(vue, None)
        except dash.SecretDansLeDashboard:
            leve = True
        cas.append(("une valeur d environnement dans la page est REFUSEE avant ecriture", leve))
    finally:
        del os.environ["ZZ_JETON_DASHBOARD"]

    for libelle, ok in cas:
        echecs += not ok
        print(f"  [{'OK     ' if ok else 'ECHEC  '}] {libelle}")
    return echecs


def prealables_absents(rapports: dict[str, dict | None]) -> dict[str, dict[str, str]]:
    """{banc: {pan: motif}} — les pans dont la mesure est tombée faute d un PRÉALABLE
    D ENVIRONNEMENT, jamais faute d un défaut du framework — TF-0299.

    Le 17/08, Docker Desktop arrêté a rendu 10 défauts du corpus en [MANQUE] (12/22) :
    indiscernables d une régression, le lecteur devait DÉDUIRE le démon absent. La section lint
    déclare déjà un ruff introuvable comme tel (TF-0226) ; même idiome ici, à ceci près que le
    préalable ne tombe pas sur une seule section mais sur les pans que la mesure a perdus — ils
    sont donc DÉRIVÉS du rapport (motif porteur du marqueur), jamais écrits en dur : une liste de
    pans « dépendants du conteneur » mentirait au premier pan ajouté.
    """
    from forge_tests.execution import PREALABLE_ABSENT

    absents: dict[str, dict[str, str]] = {}
    for nom, rapport in rapports.items():
        if not rapport:
            continue
        touches = {
            pan: motif
            for pan, motif in (rapport.get("motifs_non_couverture") or {}).items()
            if PREALABLE_ABSENT in motif
        }
        # TF-2402 : un pan peut rendre FAIL sur un constat STATIQUE (le pan `batch`, déclencheur
        # cassé) tout en ne pouvant pas mesurer sa couverture faute de préalable : son verdict
        # n est pas SKIP, il n entre donc pas dans `motifs_non_couverture`, et ses défauts de
        # couverture (H-06) s écrivaient « MANQUE » dans un arbre neuf. Sa ligne de `non_juge`,
        # préfixée par le nom du pan, porte le même marqueur : elle est lue aussi.
        pans_du_corpus = {pan for _code, pan, *_reste in CORPUS}
        for ligne in rapport.get("non_juge") or []:
            pan, separateur, _reste = str(ligne).partition(" : ")
            if separateur and pan in pans_du_corpus and PREALABLE_ABSENT in ligne:
                touches.setdefault(pan, ligne)
        if touches:
            absents[nom] = touches
    return absents


def jugement_de_forme(code_retour: int, prealables: dict[str, str]) -> str:
    """PASS, FAIL ou PREREQUIS_ABSENT — le jugement d'un oracle de FORME sur un livrable dérivé.

    TF-2467. Le dashboard se dérive du rapport du banc rouge. Quand ce rapport porte des pans dont
    le préalable d'environnement manque (arbre de travail neuf : ni `.venv` des bancs, ni
    `node_modules`, ni `dist`), la page cite leurs motifs, longs et chaînés de points-virgules, et
    `check_html.py` rend code 1 (règle L12, cinq constats bloquants mesurés le 13/11/2026) : un
    faux rouge, qui s'écrivait « S-01 NON TENU ». Ce que la page dit alors n'est pas ce qu'elle
    dirait sur un arbre prêt : le jugement n'est PAS prononcé, il est suspendu et dit pourquoi.

    Le suspens n'absout rien : le code d'un oracle qui PASSE reste PASS, un échec sans préalable
    absent reste FAIL, et `verdict_s01` ne prononce jamais TENU tant qu'un préalable manque.
    """
    if code_retour == 0:
        return "PASS"
    return "PREREQUIS_ABSENT" if prealables else "FAIL"


def indice_avis_depuis_le_verrou(bloquants: list[dict]) -> list[str]:
    """Les lignes d'indice quand le banc vert rougit par des AVIS DE DÉPENDANCES (TF-2392).

    Le verrou du banc vert épingle des versions que la base d'avis publique continue d'enrichir :
    le 09/11/2026, cinq bloquants `securite:sca` sont apparus sur un banc dont aucun octet n'avait
    bougé depuis le 12/08. Ce n'est pas une régression de la forge, et le chiffre nu ne le dit pas.
    L'indice nomme les paquets et la commande qui remonte leur verrou ; elle a été jouée le
    10/11/2026 (certifi 2026.7.22 -> 2026.10.23, urllib3 2.7.0 -> 2.8.0). Rien n'est atténué : les
    bloquants restent comptés, la section reste en échec.
    """
    paquets = sorted({
        trouve.group(1)
        for f in bloquants
        if str(f.get("id", "")).startswith("securite:sca:")
        for trouve in [re.search(r"PyPI (\S+?)@", str(f.get("message", "")))]
        if trouve
    })
    if not paquets:
        return []
    options = " ".join(f"--upgrade-package {p}" for p in paquets)
    return [
        f"AVIS PUBLIÉS DEPUIS LE VERROU du banc vert ({', '.join(paquets)}) : le calendrier, pas "
        "une régression de la forge. Remonter ces paquets, puis rejouer la recette :",
        f"cd fixtures/banc-vert/backend && uv lock {options}",
    ]


def verifier_corpus_des_bancs(
    rouge: dict, vert: dict, alteres: list[str], empreintes_avant: dict,
    prealables: dict[str, dict[str, str]] | None = None,
) -> int:
    """Le cœur historique : les défauts plantés au banc rouge, le banc vert sans bloquant."""
    # TF-0299 — les pans que le préalable manquant a privés de mesure. Un défaut de leur ressort
    # n est ni détecté ni MANQUANT : sa mesure n a pas eu lieu, et l écrire « MANQUE » serait
    # accuser le framework d une régression qu il n a pas.
    sans_mesure = set((prealables or {}).get("rouge", {}))
    suspendus: list[tuple[str, str, str]] = []
    detectes = 0
    for code, pan, libelle, prefixes, classes in CORPUS:
        trouves = _findings(rouge, prefixes, classes)
        ok = bool(trouves)
        if not ok and pan in sans_mesure:
            suspendus.append((code, pan, libelle))
            print(f"  [NON MESURABLE] {code} ({pan:<10}) {libelle}")
            continue
        detectes += ok
        marque = "DETECTE" if ok else "MANQUE "
        print(f"  [{marque}] {code} ({pan:<10}) {libelle}")
        for f in trouves[:2]:
            print(f"             -> {f['id']}")
        if len(trouves) > 2:
            print(f"             -> ... et {len(trouves) - 2} autre(s) élément(s) nommé(s)")

    if suspendus:
        print("-" * 78)
        print(
            f"  PRÉALABLE D ENVIRONNEMENT ABSENT : {len(suspendus)} défaut(s) NON MESURABLES, "
            "nommés ici"
        )
        print("  un par un — ils ne sont NI détectés NI manquants, leur mesure n a pas eu lieu :")
        for code, pan, libelle in suspendus:
            print(f"             -> {code} ({pan:<10}) {libelle}")
        for pan, motif in sorted((prealables or {}).get("rouge", {}).items()):
            print(f"             pan {pan:<12} : {motif}")

    print("-" * 78)
    print(
        f"  banc ROUGE : {detectes}/{len(CORPUS) - len(suspendus)} défauts détectés"
        + (f" ({len(suspendus)} NON MESURABLES) · " if suspendus else " · ")
        + f"{len(rouge['findings'])} findings nommés"
    )
    bloquants_vert = [f for f in vert["findings"] if f.get("severite") == "bloquant"]
    signales_vert = [f for f in vert["findings"] if f.get("severite") != "bloquant"]
    print(f"  banc VERT  : {len(bloquants_vert)} finding(s) bloquant(s) — attendu 0")
    # TF-0763 — les bloquants du vert se NOMMENT, comme les `signale` deux lignes plus bas. Un
    # chiffre nu (« 3 finding(s) bloquant(s) ») ne s instruit pas : pendant tout le mois d aout
    # la seule facon de savoir LESQUELS etait de rejouer l audit a la main hors recette. Le pan,
    # la classe et le message sont dits avec l identifiant — c est ce qui distingue « la fixture
    # verte porte un vrai defaut » de « la regle est trop large ».
    for f in bloquants_vert:
        print(
            f"                 ! {f['id']} [{f.get('pan', '?')}/{f.get('classe', '?')}] "
            f"{str(f.get('message', '')).splitlines()[0][:120]}"
        )
    for ligne in indice_avis_depuis_le_verrou(bloquants_vert):  # TF-2392
        print(f"               {ligne}")
    # TF-0299 — « 0 bloquant » sur un banc dont des pans n ont pas ete mesures est un vert
    # partiel : le dire est le meme devoir que pour le rouge, sinon la moitie saine du critere
    # se lit comme une preuve alors qu elle n en est pas une.
    sans_mesure_vert = sorted((prealables or {}).get("vert", {}))
    if sans_mesure_vert:
        print(
            f"               ATTENTION : {len(sans_mesure_vert)} pan(s) NON MESURE(S) faute d un "
            "prealable d environnement"
        )
        print(f"               ({', '.join(sans_mesure_vert)}) — ce « 0 bloquant » est PARTIEL")
    print(f"               {len(signales_vert)} signale(s) non bloquant(s), nommes :")
    for f in signales_vert:
        print(f"                 - {f['id']}")
    print(f"  verdicts   : rouge={rouge['verdict']} · vert={vert['verdict']}")

    # RT-6a — la section existe TOUJOURS, meme vide : son absence serait indiscernable d un
    # « rien a signaler », qui est precisement le silence que le framework interdit.
    for nom, rap in (("ROUGE", rouge), ("VERT", vert)):
        assert "non_testables" in rap, f"banc {nom} : section non_testables absente du rapport"
    print(
        f"  non_testables : rouge={len(rouge['non_testables'])} · "
        f"vert={len(vert['non_testables'])} (section presente dans les deux)"
    )

    # A-2/A-3 — l inventaire de modules et les seuils opposables sont des SECTIONS du rapport :
    # leur absence serait indiscernable d un « rien a dire », le silence que la forge interdit.
    for nom, rap in (("ROUGE", rouge), ("VERT", vert)):
        assert rap.get("modules"), f"banc {nom} : section modules[] absente ou vide"
        assert rap.get("seuils"), f"banc {nom} : section seuils absente du rapport"
    for entree in rouge["pans_non_couverts"] + vert["pans_non_couverts"]:
        assert entree.get("pour_couvrir"), f"pan {entree.get('pan')} : chemin de couverture absent"
    print(
        f"  modules[]     : rouge={len(rouge['modules'])} · vert={len(vert['modules'])} "
        f"({sum(1 for m in rouge['modules'] if m.get('exerce') is False)} jamais exerce(s) "
        "au rouge)"
    )
    print(f"  seuils        : {len(vert['seuils'])} seuils opposables publies au rapport")
    print(
        "  A-5 chemins   : "
        f"{len(rouge['pans_non_couverts'])} pan(s) non couvert(s) au rouge, chacun avec son "
        "`pour_couvrir`"
    )

    empreintes = sum(len(v) for v in empreintes_avant.values())
    print(
        f"  G-1 sources   : {empreintes} fichier(s) empreinte(s) "
        + ("— AUCUN altere par l audit" if not alteres else f"— ALTERES : {', '.join(alteres)}")
    )
    jeu_droits = lecture_droits(rouge, vert)
    for ligne in jeu_droits[1]:
        print(ligne)
    # Les défauts NON MESURABLES ne comptent pas comme échecs : ce serait rendre un verdict sur une
    # mesure qui n a pas eu lieu. C est le verdict d ENSEMBLE qui est suspendu (voir `verdict_s01`),
    # pas cette section qui accuse à leur place.
    return (
        (len(CORPUS) - len(suspendus) - detectes) + len(bloquants_vert) + len(alteres)
        + jeu_droits[0]
    )


def lecture_droits(rouge: dict, vert: dict) -> tuple[int, list[str]]:
    """(échecs, lignes) — la famille g est-elle JOUÉE aux deux bancs, pas seulement muette au vert ?

    TF-3034. Un banc vert dont la famille serait `SKIP` (matrice illisible, une seule session)
    passerait pour propre sans rien prouver : le vert doit l exercer et la voir PASSER, le rouge
    doit l exercer aussi (H-28 apparie le défaut, cette lecture exige que la famille ait joué).
    """
    lignes: list[str] = []
    echecs = 0
    for nom, rapport, attendu in (("ROUGE", rouge, "FAIL"), ("VERT", vert, "PASS")):
        if "droits_par_role" not in rapport:
            # Un rapport que `joindre_droits` n a pas touché : le banc n a pas de pages de droits,
            # et H-28 sort alors [MANQUE] au rouge — la lecture n ajoute pas un second échec.
            lignes.append(f"  famille g {nom:<5}: non lue (aucune seconde passe jointe au rapport)")
            continue
        famille = rapport["droits_par_role"]
        if not famille:
            echecs += 1
            lignes.append(
                f"  famille g {nom:<5}: NON JOUEE — {rapport.get('droits_par_role_verdict')}"
                " (aucune lecture de la famille au rapport du banc)"
            )
            continue
        juste = famille["statut"] == "exercee" and famille["verdict"] == attendu
        echecs += not juste
        lignes.append(
            f"  famille g {nom:<5}: {famille['statut']} / {famille['verdict']} "
            f"(attendu exercee / {attendu}) — {famille['motif']}"
            + ("" if juste else "  [ECART]")
        )
    return echecs, lignes


# --- Sections de la recette --------------------------------------------------------------------
# Le prix de la recette est celui des audits complets des bancs : mutation, navigateur,
# conteneur. Les contrôles sur pièces, eux, coûtent quelques centièmes. Les séparer permet de
# rejouer en quelques secondes le seul mécanisme qu un correctif touche, au lieu de payer trois
# minutes pour vérifier une ligne. `bancs` dit CE QU IL FAUT AUDITER pour la section — et rien
# de plus : les cahiers et le dashboard se dérivent du seul rapport rouge, auditer le banc vert
# pour eux serait une minute et demie payée pour un rapport que personne ne lit.
SECTIONS: dict[str, dict] = {
    "corpus": {
        "bancs": ("rouge", "vert"),
        # Le compte est DÉRIVÉ du corpus : écrit en dur, il aurait menti au premier défaut
        # ajouté — c est arrivé au 17e (TF-0200, pan `prompts`).
        "titre": f"{len(CORPUS)} défauts du banc rouge, banc vert sans bloquant, empreintes G-1",
    },
    "unitaire": {"bancs": (), "titre": "TF-0006 — suite unitaire du dépôt (pytest)"},
    "lint": {"bancs": (), "titre": "TF-0226 — linter du dépôt (ruff)"},
    "sql": {"bancs": (), "titre": "RT-8 — lecture SQL"},
    "qualification": {"bancs": (), "titre": "RT-6a / RT-13 — configuration absente"},
    "dette": {"bancs": (), "titre": "TF-0002 / TF-0004 — registre de dette"},
    "divergences": {"bancs": (), "titre": "RT-9 / RT-10 — gardes et montages"},
    "chemins": {"bancs": (), "titre": "A-5 / A-7 — chemins de couverture et reprise"},
    "lecture-seule": {"bancs": (), "titre": "G-1 — restauration après mutation"},
    "actions": {"bancs": (), "titre": "M2 — actions[]"},
    "jeux": {"bancs": (), "titre": "M1 — jeux de données synthétiques"},
    "cahiers": {"bancs": ("rouge",), "titre": "M1 — cahiers dérivés"},
    "dashboard": {"bancs": ("rouge",), "titre": "M2 — dashboard"},
}


def verdict_s01(
    succes: bool,
    partielle: bool,
    prealables: dict[str, dict[str, str]],
    commande: str | None = None,
) -> tuple[list[str], int]:
    """(lignes à imprimer, code de sortie) — le verdict, et RIEN d autre : TF-0299.

    Trois états déjà là, un quatrième posé ici, et l ordre entre eux est le sujet :

      - recette PARTIELLE : S-01 non prononcé (le sélecteur ne juge pas les sections tues) ;
      - **PRÉALABLE D ENVIRONNEMENT ABSENT et tout le reste vert** : S-01 non prononcé, code 3.
        C est le tranchage de TF-0299, et il suit TF-0294 à la lettre : « un verdict rendu sur une
        mesure impossible n est pas un verdict ». Un « NON TENU » ici serait le FAUX verdict que
        l item dénonce — dix défauts non mesurés ne sont pas dix régressions. La sémantique de S-01
        n est pas touchée : NON TENU garde son sens, TENU gagne une condition qu il avait déjà
        implicitement (la mesure a eu lieu) ;
      - préalable absent MAIS une section réellement rouge : « NON TENU » reste VRAI — quelque
        chose est rouge indépendamment du conteneur, et le taire au nom d une mesure manquante
        absoudrait un échec réel. Le préalable est alors dit, le verdict est rendu ;
      - rien à signaler : TENU ou NON TENU comme avant.
    """
    lignes: list[str] = []
    if prealables:
        for banc, pans in sorted(prealables.items()):
            lignes.append(
                f"  PRÉALABLE D ENVIRONNEMENT ABSENT — banc {banc} : "
                f"{len(pans)} pan(s) sans mesure ({', '.join(sorted(pans))})"
            )
    if commande and prealables:
        # TF-2467 : l'arbre de travail est neuf, et la commande qui le prépare se lit ici.
        lignes.append(f"  PRÉREQUIS ABSENT — préparer l'arbre, hors ligne : {commande}")
    if partielle:
        return lignes, 0 if succes else 1
    if prealables and succes:
        lignes.append(
            "  S-01 NON PRONONCÉ — la mesure n a pas eu lieu pour les pans ci-dessus : le corpus"
        )
        lignes.append(
            "  n a donc pas ete mesuré en entier. Ni TENU (rien ne le prouve), ni NON TENU (aucune"
        )
        lignes.append(
            "  régression constatée). Lever le préalable, puis rejouer la recette ENTIÈRE."
        )
        return lignes, 3
    lignes.append("  S-01 TENU" if succes else "  S-01 NON TENU")
    return lignes, 0 if succes else 1


def _jouer(nom: str, rouge: dict | None, vert: dict | None, contexte: dict) -> int:
    if nom == "corpus":
        return verifier_corpus_des_bancs(
            rouge, vert, contexte["alteres"], contexte["empreintes_avant"],
            contexte["prealables"],
        )
    if nom == "unitaire":
        return verifier_suite_unitaire()
    if nom == "lint":
        return verifier_lint()
    if nom == "sql":
        return verifier_lecture_sql()
    if nom == "qualification":
        return verifier_qualification() + verifier_champs_par_pan()
    if nom == "dette":
        return verifier_registre_dette()
    if nom == "divergences":
        return verifier_divergences() + verifier_gardes_multi_modules()
    if nom == "chemins":
        return verifier_chemins_de_couverture() + verifier_reprise_apres_enrichissement()
    if nom == "lecture-seule":
        return verifier_lecture_seule()
    if nom == "actions":
        return verifier_actions()
    if nom == "jeux":
        return verifier_jeux_de_donnees()
    if nom == "cahiers":
        return verifier_cahiers(rouge)
    return verifier_dashboard(rouge)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="verifier_corpus",
        description=(
            "Recette du corpus — critère de sortie S-01. Sans option, la recette ENTIÈRE est "
            "jouée et seule celle-là peut prononcer S-01."
        ),
    )
    parser.add_argument(
        "--section",
        nargs="+",
        choices=sorted(SECTIONS),
        default=None,
        metavar="SECTION",
        help=(
            "ne jouer que ces sections : "
            + " · ".join(
                f"{nom} ({'+'.join(d['bancs']) if d['bancs'] else 'sur pièces'})"
                for nom, d in SECTIONS.items()
            )
        ),
    )
    args = parser.parse_args(argv)

    choisies = list(args.section) if args.section else list(SECTIONS)
    partielle = len(choisies) < len(SECTIONS)
    a_auditer = {banc for nom in choisies for banc in SECTIONS[nom]["bancs"]}

    print("=" * 78)
    print("RECETTE PHASE 1 — critère de sortie S-01")
    if partielle:
        print(f"  SÉLECTION : {', '.join(choisies)}")
        print(f"  BANCS AUDITÉS : {', '.join(sorted(a_auditer)) or 'aucun (contrôles sur pièces)'}")

    # TF-0294 — l empreinte de l ARBRE DE TRAVAIL, relevée avant le premier contrôle. Le 15/08,
    # deux « S-01 NON TENU » ont été rendus sur un dépôt qu une campagne concurrente modifiait
    # pendant que la recette tournait : des échecs FANTÔMES, indiscernables d une régression
    # réelle, dont un a coûté une instruction complète avant d être écarté. Un verdict rendu sur
    # un arbre instable n est pas un verdict — il est donc REFUSÉ, jamais rendu NON TENU.
    arbre_avant = empreinte_arbre()
    if arbre_avant is None:
        print("  ARBRE : empreinte NON RELEVÉE (git muet) — la stabilité ne sera pas vérifiable")
    else:
        print(f"  ARBRE : {len(arbre_avant)} fichier(s) empreinté(s) à l ouverture (TF-0294)")
    print("=" * 78)

    # TF-2467 — l'arbre est-il prêt ? Relevé sans rien exécuter, AVANT les audits : un arbre de
    # travail neuf n'a ni `.venv` des bancs, ni `node_modules`, ni `dist`, et la recette le dit en
    # tête avec LA commande, au lieu de laisser un faux rouge le découvrir en fin de parcours.
    absents_arbre = preparer_arbre.prerequis_absents(RACINE) if a_auditer else []
    if absents_arbre:
        for ligne in preparer_arbre.lignes_prerequis_absents(absents_arbre, RACINE):
            print(ligne)
    commande_arbre = preparer_arbre.COMMANDE if absents_arbre else None

    # TF-3104 — un préalable PÉRIMÉ (build ou dépendances plus anciens que leurs sources, `.venv`
    # plus ancien que `uv.lock`) fait mesurer un banc qui n'est plus celui du dépôt : le 06/12/2026,
    # un `dist` du 12/08 a servi 3 refus V30 faux à la recette entière, deux fois. La péremption est
    # celle de `preparer_arbre.py` (`prerequis_perimes`), non recalculée ici. La recette s'ARRÊTE
    # avant tout banc, code 3 comme un préalable absent : même mesure impossible, même remède.
    perimes_arbre = preparer_arbre.prerequis_perimes(RACINE) if a_auditer else []
    if perimes_arbre:
        for ligne in preparer_arbre.lignes_prerequis_perimes(perimes_arbre):
            print(ligne)
        print("  RECETTE ARRÊTÉE avant tout banc — S-01 NON PRONONCÉ : un banc périmé ne se mesure")
        print("  pas (code 3, comme un préalable absent). Refaire les préalables, puis rejouer.")
        return 3

    rouge = vert = None
    contexte: dict = {"alteres": [], "empreintes_avant": {}, "prealables": {}}
    if a_auditer:
        # G-1 : l empreinte des sources des bancs AVANT tout audit. La mutation les altere le
        # temps d un mutant ; si un seul octet survit a la restauration, la recette le dit.
        bancs = [b for b in (ROUGE, VERT) if b.name.endswith(tuple(a_auditer))]
        contexte["empreintes_avant"] = {banc: _empreintes(banc) for banc in bancs}
        if "rouge" in a_auditer:
            rouge = analyser_servi(ROUGE)
        if "vert" in a_auditer:
            vert = analyser_servi(VERT)
        contexte["alteres"] = alterations(contexte["empreintes_avant"])
        # TF-0299 — relevé AVANT les sections : ce que les audits ont déclaré non mesurable faute
        # d un préalable d ENVIRONNEMENT. Les sections le lisent pour le DIRE, le verdict pour ne
        # pas prononcer sur une mesure qui n a pas eu lieu.
        contexte["prealables"] = prealables_absents({"rouge": rouge, "vert": vert})

    echecs = {nom: _jouer(nom, rouge, vert, contexte) for nom in choisies}

    # TF-0294 — second relevé, APRÈS le dernier contrôle : l arbre est-il resté celui qu on a
    # jugé ? Les altérations G-1 sont écartées — elles sont un échec MESURÉ de la restauration
    # après mutation, déjà nommé par la section `corpus`, et non le fait d une session tierce.
    bouges = instabilites(arbre_avant, empreinte_arbre(), contexte["alteres"])

    print("=" * 78)
    for nom, compte in echecs.items():
        # TF-2467 : une section qui dérive d'un audit de banc dont des pans n'ont pas été mesurés
        # ne se lit pas « OK » seul : la mesure est partielle, et la ligne le dit.
        partiel = not compte and any(
            contexte["prealables"].get(banc) for banc in SECTIONS[nom]["bancs"]
        )
        suffixe = "  [mesure partielle : préalable absent]" if partiel else ""
        print(
            f"  {'OK   ' if not compte else 'ECHEC'}  {nom:<14} {SECTIONS[nom]['titre']}{suffixe}"
        )
    succes = not any(echecs.values())
    if bouges:
        # Verdict DISTINCT : ni TENU, ni NON TENU. Ce que la recette a mesuré porte sur un état
        # du dépôt qui n existe plus — rendre un verdict serait attribuer à une régression ce qui
        # peut n être que la campagne du voisin. Code de sortie 2, pour que l appelant le
        # distingue lui aussi de l échec (1) et du succès (0).
        print(f"  ARBRE INSTABLE — VERDICT REFUSÉ : {len(bouges)} fichier(s) ont bougé pendant la")
        print("  recette. Le verdict porte sur un arbre qui n existe plus : il n est ni TENU ni")
        print("  NON TENU. Rejouer la recette sur un arbre STABLE (aucune autre session en")
        print("  écriture sur ce dépôt).")
        for ligne in bouges[:15]:
            print(f"             -> {ligne}")
        if len(bouges) > 15:
            print(f"             -> ... et {len(bouges) - 15} autre(s)")
        return 2
    if arbre_avant is None:
        print("  ARBRE : stabilité NON VÉRIFIÉE (git muet) — le verdict ci-dessous est rendu sans")
        print("  cette garantie, et cela se dit plutôt que de se taire (TF-0294).")
    if partielle:
        # Une recette partielle ne PRONONCE PAS S-01. Le dire serait le mensonge que le
        # selecteur rendrait facile : « vert » sur trois sections, silence sur les huit autres.
        non_jouees = [nom for nom in SECTIONS if nom not in choisies]
        print(
            f"  RECETTE PARTIELLE — S-01 NON PRONONCÉ ({len(non_jouees)} section(s) non "
            f"jouée(s) : {', '.join(non_jouees)})"
        )
    lignes, code = verdict_s01(succes, partielle, contexte["prealables"], commande_arbre)
    for ligne in lignes:
        print(ligne)
    return code


if __name__ == "__main__":
    sys.exit(main())

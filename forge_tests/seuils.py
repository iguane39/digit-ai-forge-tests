"""Seuils opposables — au-dessus des standards du marché, versionnés ici, affichés au rapport.

A-3. Un seuil qui vit en constante privée d un adaptateur n est pas opposable : personne ne
peut le citer, le contester, ni constater qu il a bougé entre deux audits. Trois conséquences
tirées de la campagne du 2026-08-06 :

  1. **un seul endroit.** Tous les seuils du framework sont déclarés ici, avec leur
     justification. Un adaptateur qui en invente un ailleurs est un défaut ;
  2. **au rapport.** La section `seuils` du rapport JSON porte la valeur ET la justification :
     un lecteur qui trouve le verdict sévère lit pourquoi, sans ouvrir le code ;
  3. **au-dessus du plancher.** Les valeurs usuelles du marché (80 % de lignes, 70 % de
     branches, 60 % de mutation) sont un PLANCHER de recevabilité, pas une cible. Le produit
     qui les atteint tout juste a une suite qui accompagne le code, pas qui le contredit.

Arbitrage du 2026-08-06 (mandaté par la campagne, proposition A-3 retenue telle quelle et
complétée) :

  - `mutation_globale = 0,70` — le standard de l état de l art (mutmut, Stryker) place la barre
    de recevabilité vers 0,60. Retenu 0,70 : au-dessus, sans exiger un 1,0 qui pousserait à
    supprimer les mutants gênants plutôt qu à écrire l assertion manquante ;
  - `mutation_module_metier = 0,50` — un score GLOBAL de 0,70 se tient très bien avec un module
    métier à 0,0 noyé dans la masse. C est exactement le défaut que la campagne solde : le
    seuil par module interdit la compensation. 0,50 = « au moins un mutant sur deux est vu » ;
  - `branches_module_exerce = 0,60` — porte sur les seuls modules qu une suite exerce
    RÉELLEMENT (un module jamais importé relève de `module-non-exerce`, pas d un ratio). Le
    standard usuel est 0,70 de branches sur l ENSEMBLE du code, moyenne qui laisse un module
    entier à 0 ; ici la contrainte est par module, donc plus dure à ratio nominalement plus bas.
    Elle est volontairement plus basse que 0,70 parce qu elle ne se compense pas.

La sévérité de chaque seuil est déclarée avec lui : `bloquant` fait échouer l audit, `signale`
le nomme sans le bloquer. Aucun seuil n est `signale` par confort — seulement quand la mesure
elle-même est trop grossière pour condamner (cas de l échantillonnage de mutants, voir
`mutation_module_metier`).
"""

from __future__ import annotations

# Modules d infrastructure : leur logique est celle du cadre technique, pas celle du métier.
# Tout ce qui n est PAS dans cette liste est réputé porter de la logique métier — le défaut est
# donc l exigence, jamais l exemption. Un projet dont l architecture diffère la redéclare ici.
SOCLE = frozenset(
    {
        "main", "db", "database", "migrate", "settings", "config", "conf",
        "modeles", "models", "schemas", "schema", "deps", "dependencies", "wsgi", "asgi",
    }
)

SEUILS: dict[str, dict] = {
    "mutation_globale": {
        "valeur": 0.70,
        "severite": "bloquant",
        "porte_sur": "score de mutation agrégé du pan back",
        "justification": (
            "le standard de recevabilité du marché (mutmut, Stryker) est de l ordre de 0,60 ; "
            "0,70 le dépasse sans exiger un 1,0 qui pousse à supprimer le mutant plutôt qu à "
            "écrire l assertion"
        ),
    },
    "mutation_module_metier": {
        "valeur": 0.50,
        "severite": "bloquant",
        "porte_sur": "score de mutation de CHAQUE module de logique métier muté",
        "justification": (
            "un score global de 0,70 se tient avec un module métier à 0,0 noyé dans la masse ; "
            "le seuil par module interdit la compensation — c est le défaut que la campagne "
            "A-1/A-3 solde"
        ),
    },
    "branches_module_exerce": {
        "valeur": 0.60,
        "severite": "signale",
        "porte_sur": "couverture de BRANCHES de chaque module réellement exercé par la suite",
        "justification": (
            "le standard usuel (0,70 de branches) porte sur l ensemble du code et se laisse "
            "compenser ; porté par module il est plus dur à valeur nominale plus basse. "
            "`signale` et non `bloquant` : coverage.py ne voit pas les branches implicites "
            "(ternaire, court-circuit), le ratio est donc minoré par construction"
        ),
    },
    "couverture_surface_api": {
        "valeur": 1.0,
        "severite": "bloquant",
        "porte_sur": "endpoints x codes de retour inventoriés et exercés",
        "justification": (
            "un code de retour déclaré que la suite n émet jamais est un chemin d erreur non "
            "vérifié : sur la surface d API, le standard du framework est l exhaustivité"
        ),
    },
    # TF-2173 — la surface d un outil à racine plate (sans route ni formulaire) : ses modules.
    "couverture_surface_modules": {
        "valeur": 1.0,
        "severite": "bloquant",
        "porte_sur": (
            "modules sources d un outil à racine plate (sans route ni formulaire) exercés par la "
            "suite — au moins une ligne couverte"
        ),
        "justification": (
            "un outil autonome n a aucune autre surface que ses modules ; un module que la suite "
            "n importe jamais est du code que personne n exerce, et le finding "
            "`module-non-exerce` qui le nomme est déjà bloquant — le seuil dit la même exigence "
            "au niveau du pan, et donne au score de mutation la couverture de surface que la "
            "règle conjointe lui réclame"
        ),
    },
    "couverture_surface_interface": {
        "valeur": 1.0,
        "severite": "bloquant",
        "porte_sur": "affordances (bouton, lien, formulaire) câblées",
        "justification": (
            "« une affordance est câblée, ou elle n existe pas » — une promesse d interface non "
            "tenue n a pas de fraction acceptable"
        ),
    },
    # TF-0284 — les deux seuils du pan i18n. Le premier est une exigence, le second est le
    # réglage d une HEURISTIQUE : les distinguer est le seul moyen qu un lecteur sache lequel
    # se conteste sur le fond et lequel se conteste sur la mesure.
    "couverture_surface_i18n": {
        "valeur": 1.0,
        "severite": "bloquant",
        "porte_sur": "routes servies dans chaque locale, et servies dans la bonne langue",
        "justification": (
            "une locale publiée est une promesse faite au visiteur : une route qui manque dans "
            "sa langue est une impasse, une route servie dans une autre langue est un mensonge. "
            "Ni l une ni l autre n a de fraction acceptable — mesuré le 15/08/2026 : 1 route "
            "manquante sur 201, et 9 pages sur 200 servies en français sous `/en`"
        ),
    },
    "densite_mots_outils_francais": {
        "valeur": 0.08,
        "severite": "bloquant",
        "porte_sur": (
            "part de mots-outils français dans le texte visible d une page servie sous une "
            "locale non française (heuristique du pan i18n)"
        ),
        "justification": (
            "la marge est ce qui rend ce seuil opposable malgré son caractère heuristique : un "
            "texte français mesure 0,25 à 0,40 sur ce lexique, un texte anglais reste sous "
            "0,02 — le lexique exclut délibérément les mots ambigus (`on`, `en`, `a`, `plus`, "
            "`car`). `bloquant` et non `signale` : le défaut mesuré est franc, et un constat "
            "contesté se déclare (`.forge-tests-declarations.json`), il ne s adoucit pas"
        ),
    },
    "couverture_surface_qualif": {
        "valeur": 1.0,
        "severite": "bloquant",
        "porte_sur": "routes UI parcourues sans erreur sur une instance servie et peuplée",
        "justification": (
            "une route qui rend une erreur serveur, une trace ou une console en échec est vue "
            "par le premier utilisateur : aucune fraction n est acceptable"
        ),
    },
    # TF-3015 — un écran n est « jugé » que si chacun de ses contrôles a été actionné.
    "couverture_controles_ecran": {
        "valeur": 1.0,
        "severite": "bloquant",
        "porte_sur": (
            "contrôles actionnables des écrans servis (data-fonctionnalite, champ de recherche, "
            "contrôle de ligne ou de carte) actionnés par une étape de parcours"
        ),
        "justification": (
            "un écran dont un contrôle n a jamais été cliqué, saisi ou sélectionné n est pas "
            "jugé, quel que soit son rendu : rapporté par Produit-82 le 02/12/2026, 56 écrans "
            "dits jugés et, sur l un d eux, 3 défauts trouvés à la main dès le lendemain"
        ),
    },
    # TF-3016 — une demande d affichage déclarée en invariant se joue sur chaque écran qu elle vise.
    "couverture_invariants_affichage": {
        "valeur": 1.0,
        "severite": "bloquant",
        "porte_sur": "couples écran × invariant d affichage déclarés, joués sur l instance servie",
        "justification": (
            "une demande du porteur déclarée et jamais jouée n est pas tenue pour respectée : chez "
            "Produit-82, le consommé restait en tokens alors que des euros étaient demandés "
            "(rapporté le 02/12/2026)"
        ),
    },
    # TF-3030 à TF-3037 — une surface de famille trouvée sur un écran servi se joue jusqu au bout.
    "couverture_gestes_familles": {
        "valeur": 1.0,
        "severite": "bloquant",
        "porte_sur": "gestes de famille dont la surface est trouvée sur l instance servie",
        "justification": (
            "une surface trouvée dont le geste ne se joue pas n est pas exercée : l inventaire du "
            "02/12/2026 a compté 8 familles de gestes du front qu aucun test ne jouait en "
            "navigateur"
        ),
    },
}


def valeur(nom: str) -> float:
    """Valeur du seuil nommé. Une clé inconnue est une erreur de programmation, pas un défaut."""
    return float(SEUILS[nom]["valeur"])


def severite(nom: str) -> str:
    return str(SEUILS[nom]["severite"])


def est_metier(nom_module: str) -> bool:
    """Un module porte-t-il de la logique métier ? Le défaut est OUI (l exemption se déclare).

    `nom_module` est le nom de fichier sans extension (`courrier`, `db`…). Les modules
    d infrastructure sont énumérés dans `SOCLE` — nominatifs, donc contestables.
    """
    return nom_module not in SOCLE


def au_rapport() -> dict:
    """Table des seuils telle qu elle est publiée au rapport JSON."""
    return {
        nom: {
            "valeur": detail["valeur"],
            "severite": detail["severite"],
            "porte_sur": detail["porte_sur"],
            "justification": detail["justification"],
        }
        for nom, detail in SEUILS.items()
    }

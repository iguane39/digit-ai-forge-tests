"""Registre des adaptateurs — un adaptateur = un couple (pan x technologie)."""

from forge_tests.adaptateurs import (
    accessibilite,
    affichage,
    api,
    batch,
    clavier,
    contraste,
    controles,
    data,
    dotnet,
    fichiers,
    front,
    gestes,
    i18n,
    interface,
    migrations,
    mutation,
    personas,
    plancher,
    prompts,
    qualif,
    reglages,
    rejeu,
    securite,
    supabase,
    visuel,
    workers,
)

REGISTRE = {
    "front-react": front,
    "interface-statique": interface,
    "api-fastapi": api,
    "data-sql": data,
    "migrations-sql": migrations,
    "batch-python": batch,
    "fichiers-python": fichiers,
    "mutation-python": mutation,
    "prompts-statique": prompts,
    "qualif-navigateur": qualif,
    "securite-oracles": securite,
    "accessibilite-a11y": accessibilite,
    # TF-0409 (O3) : deux familles que le parc DECLARAIT non couvertes. Le contraste avait
    # une mesure existante et jamais cablee (render_page.py V2) ; la navigation clavier
    # n'avait aucun oracle du tout.
    "contraste-wcag": contraste,
    "clavier-focus": clavier,
    "visuel-golden": visuel,
    # TF-0480 (23/08) : le PLANCHER visuel sur instance servie. La mesure tournait deja sur les
    # routes depuis TF-0409 et rendait V1/V4/L2 en meme temps que le contraste — seul le
    # contraste etait lu, le reste etait mesure puis JETE. Ce pan lit ce qui etait deja mesure.
    "plancher-rendu": plancher,
    "i18n-build-servi": i18n,
    # TF-1998 (29/10/2026) : un Worker Cloudflare sortait de tous les pans. Inventaire STATIQUE
    # de ses gestionnaires, exercé = dispatché par un test qui tourne dans le runtime Workers.
    "workers-wrangler": workers,
    # TF-2008 (29/10/2026) : `supabase/migrations/` n etait lu par aucun pan. Tables exposées,
    # RLS active, tests pgTAP sous un rôle de l API — statique, comme `prompts` et `workers`.
    "supabase-pgtap": supabase,
    # TF-2123 (04/11/2026) : aucun pan n exigeait un parcours de bout en bout PAR persona. Les
    # personas ou rôles que le produit déclare sont lus ; un persona qu aucun parcours ne cite
    # est un FAIL nommé. Statique : le jeu contre l instance servie n est pas simulé.
    "parcours-personas": personas,
    # TF-2229 (06/11/2026, D-178) : un réglage de plateforme que le produit exige est LU en campagne
    # et comparé à l attendu du registre des réglages sûrs, relié à l exigence. Sans exigence de
    # réglage : sans objet.
    "reglages-plateforme": reglages,
    # TF-3015 (02/12/2026, retour Produit-82) : 56 écrans dits « jugés » par les oracles de rendu,
    # aucun contrôle actionné par un test. Un écran n est jugé que si chacun de ses contrôles
    # (data-fonctionnalite, recherche, ligne ou carte) a été actionné par une étape de parcours,
    # mesurée dans la trace Playwright. Placé APRÈS `front` : il relit les traces de sa suite.
    "controles-parcours": controles,
    # TF-3016 (02/12/2026, retour Produit-82) : un consommé resté en tokens quand le porteur avait
    # demandé des euros. Le produit déclare ses demandes d affichage en invariants d écran
    # (sélecteur + motif interdit ou attendu), joués sur les pages servies ; sans fichier, SKIP.
    "invariants-affichage": affichage,
    # TF-2222 (reste, 03/12/2026) : le back .NET reconnu à ses manifestes (f924b20) n avait aucune
    # mesure. Le pan joue `dotnet test` et lit son rapport TRX ; sans `dotnet`, SKIP motivé.
    "dotnet-test": dotnet,
    # TF-2438 (part de forge-tests) : une recette qui consomme un état borné dans le temps (budget,
    # quota) crée son état à chaque passage ou déclare sa période de rejeu ; le pan lit la
    # déclaration (convention du pilot) et, sur commande déclarée, rejoue la recette deux fois sur
    # la même base.
    "recette-rejouable": rejeu,
    # TF-3030 à TF-3037 (05/12/2026) : 8 familles de gestes du front qu aucun geste en navigateur
    # n exerçait (inventaire du 02/12/2026). Chacune cherche sa surface sur l instance servie, joue
    # son geste et constate l effet ; sans surface, la famille sort non exercée, jamais réussie.
    # Placé APRÈS `controles` : il relit les traces de parcours déjà jouées, sans rejouer la suite.
    "gestes-familles": gestes,
}

PANS_ATTENDUS = [
    "front", "interface", "api", "data", "migrations", "batch", "fichiers", "back", "securite",
    "accessibilite", "contraste", "clavier", "visuel", "plancher", "qualif", "prompts", "i18n",
    "workers", "supabase", "parcours-personas", "reglages-plateforme", "controles",
    "invariants-affichage", "dotnet", "rejeu", "gestes",
]

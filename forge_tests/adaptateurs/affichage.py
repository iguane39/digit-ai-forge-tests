"""Adaptateur Invariants d affichage — une demande du porteur devient un invariant d écran, joué
sur les pages servies (TF-3016).

LE FAIT (Produit-82, retour du 02/12/2026). Le porteur avait demandé que le consommé s affiche en
euros ; sur un écran que les oracles de rendu disaient « jugé », il restait en tokens. La demande
n était écrite nulle part où un contrôle pouvait la lire, et aucun test ne l a jouée. Proposition
du produit : « La demande devient un invariant d écran joué sur les pages servies de la recette :
aucune cellule de consommé ou de budget ne s écrit en tokens. »

Le contrat, côté produit : `forge/invariants-affichage.json`, à côté des autres déclarations du
produit (`forge/constats-contestes.jsonl`, `forge/cas-adoptes.jsonl`), ou le fichier que nomme
`FORGE_TESTS_INVARIANTS_AFFICHAGE` ; il est lu en LECTURE SEULE (G-1) :

    {"ecrans": ["/admin/consommation"],
     "invariants": [
       {"id": "consomme-en-euros", "selecteur": "td[data-colonne=consomme]",
        "interdit": "tokens", "source": "demande du porteur du 02/12/2026"},
       {"id": "budget-en-euros", "selecteur": "td[data-colonne=budget]", "attendu": "€",
        "ecrans": ["/admin/budget"]}]}

`interdit` et `attendu` sont des expressions régulières, cherchées sans tenir compte de la casse
dans le texte RENDU de chaque élément que le sélecteur désigne ; les `ecrans` d un invariant
remplacent la liste commune. Chaque violation est nommée : écran, sélecteur, texte trouvé.

Sans fichier : `SKIP` avec son motif, jamais vert — un pan qui ne joue rien n a rien prouvé. Un
invariant mal formé est REFUSÉ et nommé. Un invariant qui ne se joue pas sur un écran déclaré
(sélecteur qui n y désigne rien, écran injoignable) y est un constat : une demande déclarée et
jamais jouée n est pas tenue pour respectée.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from pathlib import Path

from forge_tests import classes, seuils
from forge_tests.noyau import Element, Finding, SortieAdaptateur, evaluer_surface
from forge_tests.risque import coter

NOM, PAN = "invariants-affichage", "invariants-affichage"
FICHIER = "forge/invariants-affichage.json"
VARIABLE = "FORGE_TESTS_INVARIANTS_AFFICHAGE"
SEUIL = seuils.valeur("couverture_invariants_affichage")
#: Éléments lus par sélecteur et par écran ; au-delà, le rapport le dit.
PLAFOND_ELEMENTS = 200
#: Textes cités par violation ; le compte entier se dit à côté.
PLAFOND_CITES = 5

POUR_COUVRIR = (
    "déclarer les demandes d affichage du porteur dans forge/invariants-affichage.json (ou le "
    "fichier que nomme FORGE_TESTS_INVARIANTS_AFFICHAGE) : `ecrans`, puis `invariants` portant "
    "chacun `id`, `selecteur` et un motif `interdit` ou `attendu` ; et servir l instance "
    "(FORGE_TESTS_QUALIF_URL, à défaut FORGE_TESTS_BASE_URL)"
)

CHAPITRES = (
    {"code": "F9", "famille": "fonctionnel", "titre": "Invariants d affichage",
     "decoupe": "ecran", "axe_cas": "unitaire"},
)

CHAMPS_REQUIS = ("FORGE_TESTS_QUALIF_URL", "FORGE_TESTS_BASE_URL", VARIABLE)
CHAMPS_REQUIS_INSTANCE = ("FORGE_TESTS_QUALIF_URL",)

NON_JUGE = [
    "invariants-affichage : un invariant se joue sur les écrans qu il DÉCLARE, à leur "
    "chargement et sous la session de l audit ; une cellule qui n apparaît qu après un geste "
    "(fenêtre, onglet, page suivante) n est pas lue",
    "invariants-affichage : le motif se cherche dans le texte RENDU de chaque élément désigné "
    "(innerText) ; une valeur portée par un attribut, une infobulle ou une image n est pas lue",
    "invariants-affichage : le pan joue les demandes que le produit ÉCRIT dans son fichier "
    "d invariants ; une demande du porteur qui n y figure pas n est pas jouée, et son absence "
    "n est pas un constat",
]

_CLES_INVARIANT = ("id", "selecteur", "interdit", "attendu", "ecrans", "source")
_JS_TEXTES = (
    f"(elements) => elements.slice(0, {PLAFOND_ELEMENTS}).map((e) => "
    "String(e.innerText || e.textContent || '').replace(/\\s+/g, ' ').trim())"
)


def fichier(cible: Path) -> tuple[Path | None, str | None]:
    """(chemin du fichier d invariants, motif de son absence)."""
    from forge_tests.authentification import charger_env

    charger_env(cible)
    declare = (os.environ.get(VARIABLE) or "").strip()
    if declare:
        chemin = Path(declare)
        chemin = chemin if chemin.is_absolute() else Path(cible) / chemin
        if not chemin.is_file():
            return None, (
                f"invariants-affichage : {VARIABLE} désigne « {chemin} », introuvable — un "
                "chemin déclaré qui n existe pas est un refus, pas un silence"
            )
        return chemin, None
    chemin = Path(cible) / FICHIER
    if not chemin.is_file():
        return None, (
            f"invariants-affichage : aucun fichier d invariants ({FICHIER}, ou le fichier que "
            f"nomme {VARIABLE}) — aucune demande d affichage n est déclarée, rien n est joué ; ce "
            "pan ne rend jamais vert sans invariant joué"
        )
    return chemin, None


def lire(chemin: Path) -> tuple[list[dict], list[dict], str | None]:
    """(invariants retenus, invariants refusés avec leur motif, motif d un fichier illisible).

    Un invariant retenu porte `id`, `selecteur`, `interdit` et `attendu` compilés (None si
    absents), `ecrans`, `source`. Un refusé porte `id` (ou son rang) et `motif`.
    """
    try:
        donnees = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as erreur:
        return [], [], (
            f"invariants-affichage : fichier {chemin.name} illisible ({type(erreur).__name__}) — "
            "rien n est joué"
        )
    if not isinstance(donnees, dict) or not isinstance(donnees.get("invariants"), list):
        return [], [], (
            f"invariants-affichage : {chemin.name} ne porte pas de liste `invariants` — rien "
            "n est joué"
        )
    communs = donnees.get("ecrans") or []
    retenus: list[dict] = []
    refuses: list[dict] = []
    vus: set[str] = set()
    for rang, brut in enumerate(donnees["invariants"], start=1):
        if not isinstance(brut, dict):
            refuses.append({"id": f"#{rang}", "motif": "entrée qui n est pas un objet"})
            continue
        ident = str(brut.get("id") or "").strip()
        nom = ident or f"#{rang}"
        motif = None
        if not ident:
            motif = "`id` manquant"
        elif ident in vus:
            motif = "`id` déclaré deux fois"
        elif not str(brut.get("selecteur") or "").strip():
            motif = "`selecteur` manquant"
        elif not (brut.get("interdit") or brut.get("attendu")):
            motif = "ni `interdit` ni `attendu` : rien à juger"
        ecrans = brut.get("ecrans", communs)
        if motif is None and (
            not isinstance(ecrans, list)
            or not ecrans
            or not all(isinstance(e, str) and e.startswith("/") for e in ecrans)
        ):
            motif = "`ecrans` absent ou mal formé (liste de chemins commençant par « / »)"
        compiles: dict[str, re.Pattern[str] | None] = {"interdit": None, "attendu": None}
        for cle in ("interdit", "attendu"):
            if motif is None and brut.get(cle):
                try:
                    compiles[cle] = re.compile(str(brut[cle]), re.IGNORECASE)
                except re.error as erreur:
                    motif = f"`{cle}` n est pas une expression régulière valide ({erreur})"
        inconnues = sorted(set(brut) - set(_CLES_INVARIANT))
        if motif is not None:
            refuses.append({"id": nom, "motif": motif})
            continue
        vus.add(ident)
        retenus.append({
            "id": ident,
            "selecteur": str(brut["selecteur"]).strip(),
            "interdit": compiles["interdit"],
            "attendu": compiles["attendu"],
            "ecrans": list(dict.fromkeys(ecrans)),
            "source": str(brut.get("source") or ""),
            "inconnues": inconnues,
        })
    return retenus, refuses, None


def juger(invariant: dict, textes: list[str]) -> list[str]:
    """Les textes qui violent l invariant : motif interdit trouvé, ou motif attendu absent."""
    fautifs = []
    for texte in textes:
        if (invariant["interdit"] is not None and invariant["interdit"].search(texte)) or (
            invariant["attendu"] is not None and not invariant["attendu"].search(texte)
        ):
            fautifs.append(texte)
    return fautifs


def _regle(invariant: dict) -> str:
    morceaux = []
    if invariant["interdit"] is not None:
        morceaux.append(f"interdit « {invariant['interdit'].pattern} »")
    if invariant["attendu"] is not None:
        morceaux.append(f"attendu « {invariant['attendu'].pattern} »")
    return " et ".join(morceaux)


def _skip(cible: Path, notes: list[str], motif: str) -> SortieAdaptateur:
    return SortieAdaptateur(NOM, PAN, str(cible), "SKIP", non_juge=[*NON_JUGE, *notes, motif])


def analyser(cible: Path) -> SortieAdaptateur:
    from forge_tests.adaptateurs import controles, qualif
    from forge_tests.qualification import declarer

    chemin, motif = fichier(cible)
    if chemin is None:
        return _skip(cible, [], str(motif))
    retenus, refuses, illisible = lire(chemin)
    if illisible is not None:
        return _skip(cible, [], illisible)
    notes = [
        f"invariants-affichage : invariant « {r['id']} » REFUSÉ — {r['motif']}" for r in refuses
    ]
    notes.extend(
        f"invariants-affichage : invariant « {i['id']} » — clé(s) inconnue(s) ignorée(s) : "
        + ", ".join(i["inconnues"])
        for i in retenus
        if i["inconnues"]
    )
    if not retenus and not refuses:
        return _skip(cible, notes, (
            f"invariants-affichage : {chemin.name} ne déclare aucun invariant — rien n est joué"
        ))
    config = qualif._config(cible)
    base = config["base"]
    if not base:
        declarer(cible, "acces", CHAMPS_REQUIS_INSTANCE)
        return _skip(cible, notes, (
            "invariants-affichage : aucune instance servie déclarée — un invariant se joue sur "
            "les écrans SERVIS ; fournir FORGE_TESTS_QUALIF_URL (à défaut FORGE_TESTS_BASE_URL) "
            "puis `--reprendre` le rapport"
        ))
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return _skip(cible, notes, (
            "invariants-affichage : Playwright absent de l environnement de Forge Tests — "
            "`uv sync` puis `uv run playwright install chromium`"
        ))
    # (écran, id) -> {"lus": int, "fautifs": [...], "motifs": [...], "roles": [...]}
    jeu: dict[tuple[str, str], dict] = {}
    ecrans = list(dict.fromkeys(e for i in retenus for e in i["ecrans"]))
    try:
        with sync_playwright() as pw:
            navigateur = pw.chromium.launch()
            pages, notes_sessions = controles._contextes(navigateur, config)
            notes.extend(
                n.replace("controles : ", "invariants-affichage : ") for n in notes_sessions
            )
            for role, page, _contexte in pages:
                for ecran in ecrans:
                    obstacle = controles.ouvrir_ecran(page, base, ecran)
                    for invariant in retenus:
                        if ecran not in invariant["ecrans"]:
                            continue
                        case = jeu.setdefault(
                            (ecran, invariant["id"]),
                            {"lus": 0, "total": 0, "fautifs": [], "motifs": [], "roles": []},
                        )
                        etiquette = f"(rôle « {role} ») " if role else ""
                        if obstacle is not None:
                            case["motifs"].append(etiquette + obstacle)
                            continue
                        try:
                            elements = page.locator(invariant["selecteur"])
                            total = elements.count()
                            textes = elements.evaluate_all(_JS_TEXTES) if total else []
                        except Exception as erreur:  # noqa: BLE001 — sélecteur invalide : nommé
                            case["motifs"].append(
                                f"{etiquette}sélecteur illisible ({type(erreur).__name__})"
                            )
                            continue
                        if not total:
                            case["motifs"].append(
                                f"{etiquette}le sélecteur ne désigne aucun élément de l écran"
                            )
                            continue
                        case["roles"].append(role)
                        case["lus"] = max(case["lus"], len(textes))
                        case["total"] = max(case["total"], total)
                        for texte in juger(invariant, textes):
                            if texte not in case["fautifs"]:
                                case["fautifs"].append(texte)
            for _role, _page, contexte in pages:
                with contextlib.suppress(Exception):
                    contexte.close()
            navigateur.close()
    except Exception as erreur:  # noqa: BLE001 — un pan qui ne peut pas voir le DÉCLARE
        return _skip(cible, notes, (
            f"invariants-affichage : instance {base} non parcourable ({type(erreur).__name__})"
        ))
    return conclure(cible, base, chemin, retenus, refuses, jeu, notes)


def conclure(
    cible: Path,
    base: str,
    chemin: Path,
    retenus: list[dict],
    refuses: list[dict],
    jeu: dict[tuple[str, str], dict],
    notes: list[str],
) -> SortieAdaptateur:
    """Chaque couple (écran, invariant) déclaré est un élément : joué ou non, violé ou tenu."""
    elements: list[Element] = []
    exerces: set[str] = set()
    messages: dict[str, str] = {}
    violations: list[Finding] = []
    detail: list[dict] = []
    for invariant in retenus:
        regle = _regle(invariant)
        source = f" (source : {invariant['source']})" if invariant["source"] else ""
        for ecran in invariant["ecrans"]:
            identifiant = f"invariant:{ecran}|{invariant['id']}"
            libelle = (
                f"invariant « {invariant['id']} » ({invariant['selecteur']}, {regle}) sur "
                f"l écran {ecran}"
            )
            elements.append(Element(identifiant, PAN, libelle, f"{base}{ecran}", "produit"))
            case = jeu.get((ecran, invariant["id"])) or {
                "lus": 0, "total": 0, "fautifs": [], "motifs": ["écran non parcouru"], "roles": []
            }
            joue = bool(case["roles"])
            if joue:
                exerces.add(identifiant)
            else:
                messages[identifiant] = (
                    f"{libelle} : jamais joué — " + "; ".join(case["motifs"])
                    + f"{source}. Une demande déclarée qui ne se joue pas n est pas tenue pour "
                    "respectée"
                )
            if case["fautifs"]:
                cites = " · ".join(f"« {t[:80]} »" for t in case["fautifs"][:PLAFOND_CITES])
                reste = (
                    f" … et {len(case['fautifs']) - PLAFOND_CITES} autre(s)"
                    if len(case["fautifs"]) > PLAFOND_CITES else ""
                )
                violations.append(Finding(
                    id=identifiant,
                    classe=classes.INVARIANT_AFFICHAGE_VIOLE,
                    localisation=f"{base}{ecran}",
                    message=(
                        f"invariant « {invariant['id']} » violé sur l écran {ecran} : "
                        f"{len(case['fautifs'])} texte(s) distinct(s) parmi {case['lus']} "
                        f"élément(s) lu(s) par « {invariant['selecteur']} » contredisent "
                        f"{regle} — {cites}{reste}{source}"
                    ),
                    risque=coter(PAN, identifiant, f"{base}{ecran}"),
                ))
            detail.append({
                "invariant": invariant["id"], "ecran": ecran, "selecteur": invariant["selecteur"],
                "regle": regle, "source": invariant["source"],
                "statut": ("viole" if case["fautifs"] else "tenu") if joue else "non_joue",
                "elements_lus": case["lus"], "elements_designes": case["total"],
                "textes_fautifs": case["fautifs"][:PLAFOND_ELEMENTS],
                "motifs": case["motifs"], "roles": case["roles"],
            })
    for refuse in refuses:
        identifiant = f"invariant:refuse|{refuse['id']}"
        libelle = f"invariant « {refuse['id']} » de {chemin.name}"
        elements.append(Element(identifiant, PAN, libelle, str(chemin), "produit"))
        messages[identifiant] = f"{libelle} : REFUSÉ, donc jamais joué — {refuse['motif']}"
        detail.append({"invariant": refuse["id"], "statut": "refuse", "motif": refuse["motif"]})
    notes = [
        *notes,
        f"invariants-affichage : {len(retenus)} invariant(s) lu(s) dans {chemin.name}, "
        f"{len(refuses)} refusé(s) ; instance {base}",
    ]
    tronques = [d for d in detail if d.get("elements_designes", 0) > PLAFOND_ELEMENTS]
    if tronques:
        notes.append(
            f"invariants-affichage : {len(tronques)} couple(s) écran × invariant désignent plus "
            f"de {PLAFOND_ELEMENTS} éléments — seuls les {PLAFOND_ELEMENTS} premiers sont lus"
        )
    sortie = evaluer_surface(NOM, PAN, str(cible), elements, exerces, SEUIL, [*NON_JUGE, *notes])
    for finding in sortie.findings:
        if finding.id in messages:
            finding.message = messages[finding.id]
    sortie.findings.extend(violations)
    if violations:
        sortie.verdict = "FAIL"
    if sortie.surface is not None:
        sortie.surface.update({
            "instance": base,
            "fichier": str(chemin.name),
            "invariants": detail,
            "violations": len(violations),
        })
    return sortie

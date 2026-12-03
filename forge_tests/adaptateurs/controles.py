"""Adaptateur Contrôles d écran — un écran n est « jugé » que si chacun de ses contrôles a été
actionné par une étape de parcours (TF-3015).

LE FAIT (Produit-82, retour du 02/12/2026). 56 écrans étaient dits « jugés » par des oracles de
rendu ; aucun test n avait actionné leurs contrôles. Le lendemain, le porteur trouvait 3 défauts
sur l un d eux : la recherche d une table ne filtrait pas (45 lignes sur 45 après saisie), le
rôle ne se changeait pas depuis la ligne, le consommé restait en tokens. Les tests suivaient les
identifiants d exigence, jamais les tâches de l utilisateur ; le seul test du champ de recherche
vérifiait qu un nom piégé restait du texte. Un écran rendu sans défaut n est pas un écran exercé.

Ce que le pan mesure, et comment :

  - **le relevé**, sur l instance SERVIE (`FORGE_TESTS_QUALIF_URL`, à défaut
    `FORGE_TESTS_BASE_URL`), sous la session de l audit (mêmes réglages que le pan `qualif`) :
    pour chaque écran, les contrôles actionnables — éléments porteurs de `data-fonctionnalite`,
    champs de recherche (`input[type=search]`, `role=searchbox`, champ dont le nom, l étiquette
    ou l indication dit recherche ou filtre), contrôles d une ligne de table ou d une carte
    (boutons, liens, listes, champs). Un contrôle de ligne se compte par FAMILLE (même colonne,
    même position) : la liste de rôle de 45 lignes est un contrôle, pas 45 ;
  - **les gestes**, mesurés PENDANT le parcours : la trace Playwright de la suite e2e du produit
    (jouée par cet audit, comme pour le pan `front`), le parcours Python autonome que le produit
    déclare (`FORGE_TESTS_PARCOURS_PYTHON`, joué par cet audit sous une injection de trace, sans
    rien modifier au produit : TF-3028), ou les traces que le produit déclare
    (`FORGE_TESTS_PARCOURS_TRACES`). Chaque clic, saisie ou sélection y porte l instantané du
    document, élément visé marqué par Playwright ; la clé de cet élément se calcule par le MÊME
    script que le relevé, sur le document de l instant du geste (`trace_parcours`) ;
  - **le verdict** : un écran dont un contrôle n a jamais été actionné n est pas jugé ; chaque
    contrôle manquant est un constat nommé (écran, sélecteur, libellé), et le pan échoue.

Les écrans relevés sont ceux que jugent les pans de rendu (`accessibilite.routes_a_auditer`),
plus ceux que le parcours a traversés : un écran qu aucun parcours n ouvre est exactement celui
dont les contrôles n ont jamais été actionnés.

**TF-3017, part de parcours** — pour chaque contrôle de ligne ou de carte, le relevé expose au
rapport sa cible STATIQUE (méthode, adresse, valeur) quand le HTML la porte (lien, bouton de
formulaire, `formaction`), ligne par ligne. Rien n est jugé : un gestionnaire JavaScript n a pas
de cible lisible, et la comparaison des effets appartient à forge-design.
"""

from __future__ import annotations

import contextlib
import os
import re
from pathlib import Path
from urllib.parse import urlparse

from forge_tests import parcours_python, seuils, trace_parcours
from forge_tests.noyau import Element, SortieAdaptateur, evaluer_surface

NOM, PAN = "controles-parcours", "controles"
SEUIL = seuils.valeur("couverture_controles_ecran")

#: Les archives de trace que le produit déclare (fichiers `.zip` ou dossiers, virgule), lues EN
#: PLUS de celles de la suite e2e jouée par l audit — un parcours joué ailleurs (intégration
#: continue) se mesure sans être rejoué.
VARIABLE_TRACES = "FORGE_TESTS_PARCOURS_TRACES"

POUR_COUVRIR = (
    "servir une instance PEUPLÉE (FORGE_TESTS_QUALIF_URL, à défaut FORGE_TESTS_BASE_URL) et donner "
    "un parcours mesurable : la suite Playwright du projet, jouée sous trace par l audit (voir le "
    "pan front), ou la commande d un parcours Python autonome (sync_playwright, sans pytest) "
    "déclarée par FORGE_TESTS_PARCOURS_PYTHON, que l audit joue sous trace sans rien modifier au "
    "produit, ou les archives trace.zip d un parcours joué ailleurs, déclarées par "
    "FORGE_TESTS_PARCOURS_TRACES (fichiers ou dossiers, virgule). Puis écrire, pour chaque "
    "contrôle nommé, l étape de parcours qui le clique, le saisit ou le sélectionne"
)

CHAPITRES = (
    {"code": "F8", "famille": "fonctionnel", "titre": "Contrôles d écran actionnés",
     "decoupe": "ecran", "axe_cas": "unitaire"},
)

# RT-13 : ce qui débloque CE pan — l URL d instance, partagée avec `qualif`, et les traces d un
# parcours joué ailleurs. Les champs de session restent revendiqués par `qualif` seul (TF-0222) :
# le relevé se fait sous la même identité, et c est au nom de ce pan qu elle se réclame.
CHAMPS_REQUIS = (
    "FORGE_TESTS_QUALIF_URL", "FORGE_TESTS_PARCOURS_TRACES", "FORGE_TESTS_PARCOURS_PYTHON",
)
CHAMPS_REQUIS_INSTANCE = ("FORGE_TESTS_QUALIF_URL",)

NON_JUGE = [
    "controles : le relevé lit chaque écran à son chargement, sous la session de l audit ; un "
    "contrôle qui n apparaît qu après un geste (fenêtre modale, menu déplié, ligne ajoutée) ou "
    "qui est réservé à un rôle sans session n est pas relevé — il échappe au constat, il n est "
    "pas pour autant déclaré actionné",
    "controles : un contrôle de ligne ou de carte se compte par famille (même colonne, même "
    "position dans la ligne) : un geste sur une ligne vaut pour toutes — le pan dit qu aucune "
    "ligne n a été actionnée, il ne dit pas que chaque ligne fonctionne",
    "controles : « actionné » veut dire qu une étape de parcours a cliqué, saisi ou sélectionné "
    "le contrôle, ce que la trace Playwright prouve ; que l étape ait AFFIRMÉ l effet du geste "
    "(la table filtrée, le rôle changé) n est pas jugé ici",
    "controles : seul un parcours Playwright laisse une trace lisible (suite e2e jouée par "
    "l audit, parcours Python déclaré par FORGE_TESTS_PARCOURS_PYTHON, ou archives déclarées par "
    "FORGE_TESTS_PARCOURS_TRACES) ; un parcours Cypress ou Selenium n est pas mesuré",
    "controles : un champ de recherche se reconnaît à son type (search), à son rôle (searchbox), "
    "à son nom `q` ou à un indice (recherche, filtre, search, query) dans son nom, son "
    "étiquette ou son indication ; un champ qui filtre une table sans aucun de ces indices n est "
    "pas relevé comme tel",
    "controles : un geste dans un cadre imbriqué (iframe) ou un DOM fantôme (shadow DOM) n est "
    "rattaché à aucun écran : il est compté à part au rapport, jamais rattaché au hasard",
    "controles : l écran de la trace et l écran relevé se rapprochent par leur CHEMIN ; un "
    "parcours joué contre une autre instance que celle du relevé est rapproché ainsi, et le "
    "rapport nomme les deux origines",
    "controles : la cible d un contrôle de ligne (TF-3017) n est lue que dans le HTML (lien, "
    "bouton de formulaire, formaction) ; un gestionnaire JavaScript n a pas de cible lisible, "
    "et aucune cible n est jugée",
]

#: Au-delà, les écrans ne sont pas relevés et le rapport en donne le compte.
PLAFOND_ECRANS = 60
#: Au-delà, les gestes ne sont pas rattachés et le rapport en donne le compte.
PLAFOND_GESTES = 800
#: Cibles statiques exposées par contrôle de ligne (TF-3017) ; le total se dit à côté.
PLAFOND_CIBLES = 10

_NATURES = {
    "fonctionnalite": "fonctionnalité",
    "recherche": "champ de recherche",
    "ligne": "contrôle de ligne",
    "carte": "contrôle de carte",
}

_SEGMENTS_MIRE = re.compile(r"(?:login|connexion|signin|sign-in|auth|session)", re.IGNORECASE)

# Le MÊME script relève les contrôles d un écran servi (`releve`) et calcule la clé de l élément
# qu un geste a visé dans un instantané de trace (`cible`) : une seule définition de la clé, donc
# aucune dérive possible entre ce qui est relevé et ce qui est dit actionné.
_JS_CONTROLES = r"""(mode) => {
  const CONTROLE = 'a[href], button, select, textarea, input:not([type=hidden]), '
    + '[role=button], [role=link], [role=checkbox], [role=switch], [role=combobox], '
    + '[role=radio], [role=menuitem], [role=tab], [role=searchbox]';
  const RECHERCHE = /(recherch|search|filtr|cherch|query)/i;
  const EXCLUS_CARTE = 'nav, header, footer, menu, [role=navigation], [role=menu], '
    + '[role=menubar], [role=tablist], [role=toolbar]';
  const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();
  const court = (s, n) => {
    s = norm(s);
    n = n || 60;
    return s.length > n ? s.slice(0, n - 1) + '…' : s;
  };
  const q = (v) => JSON.stringify(String(v));
  const tag = (el) => el.tagName.toLowerCase();
  const echapper = (v) => (window.CSS && CSS.escape) ? CSS.escape(v) : String(v);
  const signature = (el) => {
    let s = tag(el);
    if (s === 'input') s += '[type=' + (el.getAttribute('type') || 'text').toLowerCase() + ']';
    const role = el.getAttribute('role');
    if (role) s += '[role=' + role + ']';
    return s;
  };
  const chemin = (n) => {
    const segments = [];
    for (let x = n; x && x.nodeType === 1 && x !== document.documentElement; x = x.parentElement) {
      if (x.id) { segments.unshift('#' + echapper(x.id)); break; }
      const t = tag(x);
      const freres = x.parentElement
        ? Array.from(x.parentElement.children).filter((c) => c.tagName === x.tagName) : [x];
      segments.unshift(freres.length > 1 ? t + ':nth-of-type(' + (freres.indexOf(x) + 1) + ')' : t);
      if (t === 'body') break;
    }
    return segments.join(' > ');
  };
  const nomDe = (n) => {
    if (n.id) return '#' + n.id;
    const f = n.getAttribute('data-fonctionnalite');
    if (f) return '[data-fonctionnalite=' + q(f) + ']';
    const a = norm(n.getAttribute('aria-label'));
    if (a) return '[aria-label=' + q(a) + ']';
    if (tag(n) === 'table' && n.caption && norm(n.caption.textContent)) {
      return 'table « ' + court(n.caption.textContent, 40) + ' »';
    }
    const memes = Array.from(document.getElementsByTagName(n.tagName));
    return tag(n) + ':' + (memes.indexOf(n) + 1);
  };
  const selecteurDe = (n) => {
    const f = n.getAttribute('data-fonctionnalite');
    if (f !== null) return '[data-fonctionnalite=' + q(f) + ']';
    if (n.id) return '#' + echapper(n.id);
    const a = n.getAttribute('aria-label');
    if (norm(a)) return tag(n) + '[aria-label=' + q(a) + ']';
    return chemin(n);
  };
  const libelleDe = (el) => {
    const a = norm(el.getAttribute('aria-label'));
    if (a) return court(a);
    const lb = el.getAttribute('aria-labelledby');
    if (lb) {
      const t = lb.split(/\s+/).map((i) => document.getElementById(i)).filter(Boolean)
        .map((x) => x.textContent).join(' ');
      if (norm(t)) return court(t);
    }
    if (el.labels && el.labels.length) {
      const t = Array.from(el.labels).map((l) => l.textContent).join(' ');
      if (norm(t)) return court(t);
    }
    const ph = norm(el.getAttribute('placeholder'));
    if (ph) return court(ph);
    const ti = norm(el.getAttribute('title'));
    if (ti) return court(ti);
    if (tag(el) === 'select') {
      const o = el.options && el.options[el.selectedIndex];
      return court('liste : ' + (o ? o.textContent : ''));
    }
    const tx = norm(el.innerText !== undefined ? el.innerText : el.textContent);
    if (tx) return court(tx);
    const v = norm(el.getAttribute('value'));
    if (v) return court(v);
    const img = el.querySelector && el.querySelector('img[alt]');
    return img ? court(img.alt) : '';
  };
  const estRecherche = (el) => {
    if (el.matches('input[type=search], [role=searchbox]')) return true;
    if (!el.matches('input:not([type]), input[type=text], input[type=""]')) return false;
    if (el.closest('[role=search], search')) return true;
    if (el.getAttribute('name') === 'q') return true;
    const indices = [el.id, el.getAttribute('name'), el.getAttribute('placeholder'),
      el.getAttribute('aria-label'), el.getAttribute('title')];
    if (el.labels) Array.from(el.labels).forEach((l) => indices.push(l.textContent));
    return indices.some((t) => RECHERCHE.test(t || ''));
  };
  const cleRecherche = (el) => {
    if (el.id) return 'recherche:#' + el.id;
    const n = el.getAttribute('name');
    if (n) return 'recherche:[name=' + n + ']';
    const a = norm(el.getAttribute('aria-label'));
    if (a) return 'recherche:[aria-label=' + a + ']';
    const p = norm(el.getAttribute('placeholder'));
    if (p) return 'recherche:[placeholder=' + p + ']';
    return 'recherche:' + chemin(el);
  };
  const estCellule = (c) => c.tagName === 'TD' || c.tagName === 'TH';
  const itemDe = (el) => {
    const tr = el.closest('tr');
    if (tr) {
      const table = tr.closest('table');
      const cellules = Array.from(tr.children).filter(estCellule);
      const entete = tr.closest('thead')
        || (cellules.length && cellules.every((c) => c.tagName === 'TH'));
      if (table && !entete) {
        return { nature: 'ligne', item: tr, conteneur: table, cellules, rangee: 'tr' };
      }
    }
    const r = el.closest('[role=row]');
    if (r && !r.querySelector('[role=columnheader]')) {
      const conteneur = r.closest('[role=grid], [role=table], [role=treegrid]') || r.parentElement;
      const cellules = Array.from(
        r.querySelectorAll('[role=cell], [role=gridcell], [role=rowheader]'))
        .filter((c) => c.closest('[role=row]') === r);
      return { nature: 'ligne', item: r, conteneur, cellules, rangee: '[role=row]' };
    }
    const c = el.closest(
      'article, li, [role=listitem], [role=article], [class*=card i], [class*=carte i]');
    if (c && c.parentElement && !c.closest(EXCLUS_CARTE)) {
      const pareils = Array.from(c.parentElement.children).filter((x) => x.tagName === c.tagName);
      if (pareils.length >= 2) {
        return { nature: 'carte', item: c, conteneur: c.parentElement, cellules: null,
          rangee: tag(c) };
      }
    }
    return null;
  };
  const positionDans = (el, it) => {
    const sig = signature(el);
    let zone = it.item;
    let prefixe = '';
    let colonne = null;
    if (it.cellules) {
      const cellule = it.cellules.find((x) => x.contains(el));
      if (cellule) {
        colonne = it.cellules.indexOf(cellule);
        prefixe = 'c' + colonne + ':';
        zone = cellule;
      }
    }
    const memes = Array.from(zone.querySelectorAll(CONTROLE)).filter((x) => signature(x) === sig);
    return { position: prefixe + sig + '#' + memes.indexOf(el), colonne, sig };
  };
  const nomValeur = (el) => (el.getAttribute('name')
    ? el.getAttribute('name') + '=' + (el.value || '') : null);
  const cibleDe = (el) => {
    const t = tag(el);
    if (t === 'a' && el.hasAttribute('href')) {
      return { methode: 'GET', adresse: el.href, valeur: null };
    }
    const form = el.form || el.closest('form');
    const type = (el.getAttribute('type') || (t === 'button' ? 'submit' : '')).toLowerCase();
    const soumet = (t === 'button' && type === 'submit')
      || (t === 'input' && (type === 'submit' || type === 'image'));
    if (soumet && (form || el.hasAttribute('formaction'))) {
      const methode = el.getAttribute('formmethod') || (form && form.getAttribute('method'));
      // `formAction` rend l adresse du DOCUMENT quand l attribut manque : l action du formulaire
      // est alors la seule cible juste.
      return {
        methode: (methode || 'get').toUpperCase(),
        adresse: el.hasAttribute('formaction') ? el.formAction : (form ? form.action : null),
        valeur: nomValeur(el),
      };
    }
    if (form && (t === 'select' || t === 'input' || t === 'textarea')) {
      return {
        methode: (form.getAttribute('method') || 'get').toUpperCase(),
        adresse: form.action || null,
        valeur: nomValeur(el),
      };
    }
    return null;
  };
  const selecteurRecherche = (el) => {
    if (el.id) return '#' + echapper(el.id);
    const n = el.getAttribute('name');
    return n ? tag(el) + '[name=' + q(n) + ']' : chemin(el);
  };
  const cleDe = (el) => {
    const f = el.getAttribute('data-fonctionnalite');
    if (f !== null) {
      return { cle: 'fonctionnalite:' + f, nature: 'fonctionnalite', selecteur: selecteurDe(el) };
    }
    if (estRecherche(el)) {
      return { cle: cleRecherche(el), nature: 'recherche', selecteur: selecteurRecherche(el) };
    }
    if (!el.matches(CONTROLE)) return null;
    const it = itemDe(el);
    if (!it) return null;
    const p = positionDans(el, it);
    const zone = p.colonne === null ? '' : ' > :nth-child(' + (p.colonne + 1) + ')';
    return { cle: it.nature + ':' + nomDe(it.conteneur) + ':' + p.position, nature: it.nature,
      selecteur: selecteurDe(it.conteneur) + ' ' + it.rangee + zone + ' ' + p.sig, it };
  };
  if (mode === 'cible') {
    const cles = [];
    for (const marque of document.querySelectorAll('[__playwright_target__]')) {
      let x = marque;
      for (; x && x.nodeType === 1 && x !== document.documentElement; x = x.parentElement) {
        const c = cleDe(x);
        if (c && !cles.includes(c.cle)) cles.push(c.cle);
      }
    }
    return cles;
  }
  const visible = (el) => {
    if (!el.getClientRects().length) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none';
  };
  const candidats = new Set([
    ...document.querySelectorAll('[data-fonctionnalite]'),
    ...document.querySelectorAll('input, [role=searchbox]'),
    ...document.querySelectorAll(CONTROLE),
  ]);
  const parCle = new Map();
  for (const el of candidats) {
    if (!visible(el)) continue;
    const c = cleDe(el);
    if (!c) continue;
    let e = parCle.get(c.cle);
    if (!e) {
      e = { cle: c.cle, nature: c.nature, selecteur: c.selecteur, libelle: libelleDe(el),
        occurrences: 0, desactive: false, cibles: [], cibles_total: 0 };
      parCle.set(c.cle, e);
    }
    e.occurrences += 1;
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') e.desactive = true;
    if (c.it) {
      const cible = cibleDe(el);
      if (cible) {
        e.cibles_total += 1;
        if (e.cibles.length < %(plafond_cibles)d) {
          const premiere = c.it.cellules && c.it.cellules.length ? c.it.cellules[0] : c.it.item;
          const rangees = Array.from(c.it.conteneur.querySelectorAll(c.it.rangee))
            .filter((x) => !x.closest('thead') && !x.querySelector('[role=columnheader]'));
          e.cibles.push({ rang: rangees.indexOf(c.it.item),
            ligne: court(premiere.textContent, 40), ...cible });
        }
      }
    }
  }
  return Array.from(parCle.values());
}""".replace("%(plafond_cibles)d", str(PLAFOND_CIBLES))


def instance(cible: Path) -> str:
    """L instance servie relevée : celle du pan qualif (peuplée), à défaut l instance de rendu."""
    from forge_tests.adaptateurs import qualif

    return qualif._config(cible)["base"]


def _chemin_d_ecran(url: str) -> str:
    """Le chemin d écran d une adresse : son chemin, plus sa route d ancre (`#/…`) s il y en a."""
    morceaux = urlparse(url)
    chemin = (morceaux.path or "/").rstrip("/") or "/"
    if morceaux.fragment.startswith("/"):
        chemin = chemin.rstrip("/") + "/#" + morceaux.fragment
    return chemin


def _origine(url: str) -> str:
    morceaux = urlparse(url)
    return f"{morceaux.scheme}://{morceaux.netloc}" if morceaux.netloc else ""


def parcours_mesure(cible: Path) -> tuple[list[Path], str, str | None]:
    """(archives de trace, provenance, motif quand il n y en a aucune).

    Déclarées par le produit (archives, ou commande d un parcours Python que cet audit joue sous
    trace, TF-3028) : elles sont lues, et la suite JavaScript n est pas rejouée pour autant. Sans
    déclaration, le parcours est la suite e2e du produit jouée sous trace par CET audit — le pan
    `front` l a déjà jouée dans un audit complet ; sinon ce pan la joue, une fois.
    """
    from forge_tests import execution
    from forge_tests.authentification import charger_env

    charger_env(cible)
    brut = (os.environ.get(VARIABLE_TRACES) or "").strip()
    de_l_audit = execution.traces_du_parcours(cible)
    python = parcours_python.jouer(cible)
    if brut or python is not None:
        chemins = []
        for morceau in brut.split(","):
            if morceau.strip():
                chemin = Path(morceau.strip())
                chemins.append(chemin if chemin.is_absolute() else Path(cible) / chemin)
        declarees = trace_parcours.archives(chemins)
        jouees = python.archives if python is not None else []
        retenues = declarees + jouees
        retenues += [a for a in de_l_audit or [] if a not in retenues]
        if not retenues:
            motifs = []
            if brut:
                motifs.append(
                    f"controles : {VARIABLE_TRACES} déclarée, mais aucune archive de trace "
                    f"lisible sous {', '.join(str(c) for c in chemins)} — une archive valide est "
                    "un `.zip` qui porte un fichier `.trace` (`--trace on` de Playwright)"
                )
            if python is not None and python.motif:
                motifs.append(python.motif)
            return [], "", " ; ".join(motifs)
        origines = []
        if declarees:
            origines.append(f"archives déclarées par {VARIABLE_TRACES} ({len(declarees)})")
        if jouees:
            origines.append(
                f"parcours Python déclaré par {parcours_python.VARIABLE}, joué sous trace par cet "
                f"audit ({len(jouees)} archive(s))"
            )
        if de_l_audit:
            origines.append(f"la suite e2e jouée sous trace par cet audit ({len(de_l_audit)})")
        return retenues, ", plus ".join(origines), None
    if de_l_audit is None:
        execution.front_execute(str(cible))
        de_l_audit = execution.traces_du_parcours(cible) or []
    if de_l_audit:
        return de_l_audit, (
            f"suite e2e du produit jouée sous trace par cet audit ({len(de_l_audit)} archive(s))"
        ), None
    return [], "", (
        "controles : aucun parcours mesuré — "
        + execution.motif_indisponibilite(cible, "front", "suite e2e non exécutée sous trace")
        + f" ; ou déclarer la commande d un parcours Python autonome (sync_playwright, sans "
        f"pytest) par {parcours_python.VARIABLE} : l audit la joue sous trace, sans rien modifier "
        f"au produit ; ou déclarer les traces d un parcours joué ailleurs par {VARIABLE_TRACES}"
    )


def _ecrans(
    cible: Path, urls: list[str]
) -> tuple[dict[str, dict], list[tuple[str, re.Pattern[str]]], str, list[str]]:
    """Écrans à relever : ceux que jugent les pans de rendu, plus ceux que le parcours a ouverts.

    Rend ({clé d écran: {ecran, concret, origines}}, motifs des routes déclarées, provenance des
    routes, notes).
    """
    from forge_tests.adaptateurs.accessibilite import _concretiser, routes_a_auditer
    from forge_tests.adaptateurs.front import motif_de_route

    notes: list[str] = []
    routes, provenance = routes_a_auditer(cible)
    motifs = [(route, motif_de_route(route)) for route in routes if "*" not in route]
    ecrans: dict[str, dict] = {}
    for route in routes:
        concret, motif = _concretiser(route)
        if concret is None:
            notes.append(f"controles : {motif}")
            continue
        ecrans.setdefault(route, {"ecran": route, "concret": concret, "origines": ["rendu"]})
    for url in urls:
        cle, chemin = cle_d_ecran(url, motifs)
        entree = ecrans.setdefault(cle, {"ecran": cle, "concret": chemin, "origines": []})
        if "parcours" not in entree["origines"]:
            # L adresse que le parcours a réellement ouverte prime sur une valeur d exemple :
            # elle porte une donnée qui existe sur l instance.
            entree["concret"] = chemin
            entree["origines"].append("parcours")
    return ecrans, motifs, provenance, notes


def cle_d_ecran(url: str, motifs: list[tuple[str, re.Pattern[str]]]) -> tuple[str, str]:
    """(clé de l écran, chemin concret) d une adresse : la route déclarée qui l apparie, sinon son
    chemin dont les identifiants sont génériques (`/fiche/{id}`, comme le cahier)."""
    from forge_tests.livrables.surface import gabarit_adresse

    chemin = _chemin_d_ecran(url)
    sans_ancre = chemin.split("/#", 1)[0] or "/"
    for route, motif in motifs:
        if motif.match(sans_ancre) and "/#" not in chemin:
            return route, chemin
    return gabarit_adresse(chemin), chemin


def _gestes(navigateur, parcours: list[trace_parcours.Parcours], motifs) -> dict:  # noqa: ANN001
    """Clés actionnées par écran, calculées sur le document de l instant de chaque geste."""
    bilan = {
        "par_ecran": {}, "rattaches": 0, "sans_cle": 0, "hors_cadre": 0, "au_dela_du_plafond": 0,
        "par_geste": {},
    }
    contexte = navigateur.new_context()
    # Le document d un instantané ne charge rien : aucune requête ne sort du bac à sable.
    contexte.route("**/*", lambda route: route.abort())
    page = contexte.new_page()
    traites = 0
    try:
        for unite in parcours:
            for geste in unite.gestes:
                document = geste.document()
                if document is None:
                    continue
                if not geste.principal:
                    bilan["hors_cadre"] += 1
                    continue
                if traites >= PLAFOND_GESTES:
                    bilan["au_dela_du_plafond"] += 1
                    continue
                traites += 1
                try:
                    page.set_content(document, wait_until="domcontentloaded", timeout=15000)
                    cles = page.evaluate(_JS_CONTROLES, "cible") or []
                except Exception:  # noqa: BLE001 — un document illisible se compte, il n accuse pas
                    cles = []
                if not cles:
                    bilan["sans_cle"] += 1
                    continue
                ecran, _ = cle_d_ecran(geste.url, motifs)
                bilan["par_ecran"].setdefault(ecran, set()).update(cles)
                bilan["rattaches"] += 1
                bilan["par_geste"][geste.geste] = bilan["par_geste"].get(geste.geste, 0) + 1
    finally:
        with contextlib.suppress(Exception):
            contexte.close()
    return bilan


def _contextes(navigateur, config: dict) -> tuple[list[tuple[str, object, object]], list[str]]:  # noqa: ANN001
    """Une page par session déclarée, ouverte avec les réglages du pan qualif (TF-0222, TF-0316)."""
    from forge_tests.adaptateurs import qualif

    notes: list[str] = []
    pages: list[tuple[str, object, object]] = []
    sessions, alertes = qualif.sessions_declarees(config)
    notes.extend(f"controles : {a.removeprefix('qualif : ')}" for a in alertes)
    for session in sessions:
        vue = {**config, "storage_state": session["storage_state"]}
        options, alertes_options = qualif._options_contexte(vue)
        notes.extend(f"controles : {a.removeprefix('qualif : ')}" for a in alertes_options)
        contexte = navigateur.new_context(**options)
        if config.get("bearer"):
            contexte.set_extra_http_headers(
                {"Authorization": qualif._entete_autorisation(config["bearer"])}
            )
        page = contexte.new_page()
        if not qualif.session_fournie(vue):
            etat = qualif._connecter(page, vue)
            if etat.get("motif"):
                notes.append(f"controles : session non ouverte — {etat['motif']}")
        pages.append((session["role"], page, contexte))
    return pages, notes


def ouvrir_ecran(page, base: str, concret: str) -> str | None:  # noqa: ANN001
    """Ouvre un écran servi ; rend le motif qui empêche de le lire, ou None s il est rendu.

    Partagé avec le pan `invariants-affichage` (TF-3016) : un écran qui répond en erreur, qui
    redirige ailleurs ou qui affiche la mire n est pas l écran demandé, et rien n y est lu.
    """
    try:
        reponse = page.goto(base + concret, wait_until="networkidle", timeout=45000)
    except Exception as erreur:  # noqa: BLE001 — un écran injoignable est nommé, il n accuse pas
        return f"navigation impossible ({type(erreur).__name__})"
    statut = reponse.status if reponse is not None else None
    if statut is not None and statut >= 400:
        return f"HTTP {statut}"
    arrivee = _chemin_d_ecran(page.url)
    if arrivee != _chemin_d_ecran(base + concret):
        return f"redirigé vers {arrivee} — l écran demandé n a pas été rendu"
    try:
        mire = page.locator("input[type=password]:visible").count() > 0
    except Exception:  # noqa: BLE001
        mire = False
    if mire and not _SEGMENTS_MIRE.search(concret):
        return "une mire de connexion s affiche à la place de l écran (session absente ?)"
    return None


def _relever(page, base: str, ecran: dict) -> tuple[list[dict] | None, str | None]:  # noqa: ANN001
    """Les contrôles d un écran servi, ou None avec le motif qui empêche de le relever."""
    obstacle = ouvrir_ecran(page, base, ecran["concret"])
    if obstacle is not None:
        return None, obstacle
    try:
        return list(page.evaluate(_JS_CONTROLES, "releve") or []), None
    except Exception as erreur:  # noqa: BLE001
        return None, f"relevé impossible ({type(erreur).__name__})"


def _skip(cible: Path, notes: list[str], motif: str) -> SortieAdaptateur:
    return SortieAdaptateur(NOM, PAN, str(cible), "SKIP", non_juge=[*NON_JUGE, *notes, motif])


def analyser(cible: Path) -> SortieAdaptateur:
    from forge_tests.adaptateurs import qualif
    from forge_tests.qualification import declarer

    config = qualif._config(cible)
    base = config["base"]
    if not base:
        declarer(cible, "acces", CHAMPS_REQUIS_INSTANCE)
        return _skip(cible, [], (
            "controles : aucune instance servie déclarée — le relevé des contrôles se fait sur "
            "les écrans SERVIS ; fournir FORGE_TESTS_QUALIF_URL (à défaut FORGE_TESTS_BASE_URL) "
            "puis `--reprendre` le rapport"
        ))
    archives, provenance, motif = parcours_mesure(cible)
    joue = parcours_python.jouer(cible)  # déjà joué par `parcours_mesure` : le même résultat
    notes_python = [*joue.notes, *parcours_python.NON_JUGE] if joue is not None else []
    if motif is not None:
        return _skip(cible, notes_python, motif)
    lus = [trace_parcours.lire(archive) for archive in archives]
    notes = [
        f"controles : archive de trace {p.source} non lue — {p.illisible}"
        for p in lus
        if p.illisible
    ]
    notes.extend(notes_python)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return _skip(cible, notes, (
            "controles : Playwright absent de l environnement de Forge Tests — `uv sync` puis "
            "`uv run playwright install chromium`"
        ))
    urls = [url for p in lus for url in p.ecrans]
    ecrans, motifs, provenance_routes, notes_ecrans = _ecrans(cible, urls)
    notes.extend(notes_ecrans)
    a_relever = list(ecrans.values())[:PLAFOND_ECRANS]
    if len(ecrans) > PLAFOND_ECRANS:
        notes.append(
            f"controles : {len(ecrans)} écrans, {PLAFOND_ECRANS} relevés (plafond) — les "
            f"{len(ecrans) - PLAFOND_ECRANS} autres ne sont pas jugés : "
            + ", ".join(sorted(ecrans)[PLAFOND_ECRANS:PLAFOND_ECRANS + 10])
        )
    releves: dict[str, dict] = {}
    try:
        with sync_playwright() as pw:
            navigateur = pw.chromium.launch()
            bilan = _gestes(navigateur, lus, motifs)
            pages, notes_sessions = _contextes(navigateur, config)
            notes.extend(notes_sessions)
            for role, page, _contexte in pages:
                for ecran in a_relever:
                    controles, motif_ecran = _relever(page, base, ecran)
                    entree = releves.setdefault(
                        ecran["ecran"], {"controles": {}, "motifs": [], "roles": []}
                    )
                    if controles is None:
                        entree["motifs"].append(
                            (f"(rôle « {role} ») " if role else "") + str(motif_ecran)
                        )
                        continue
                    entree["roles"].append(role)
                    for controle in controles:
                        deja = entree["controles"].get(controle["cle"])
                        if deja is None or controle["occurrences"] > deja["occurrences"]:
                            entree["controles"][controle["cle"]] = controle
            for _role, _page, contexte in pages:
                with contextlib.suppress(Exception):
                    contexte.close()
            navigateur.close()
    except Exception as erreur:  # noqa: BLE001 — un pan qui ne peut pas voir le DÉCLARE
        return _skip(
            cible, notes, f"controles : instance {base} non relevable ({type(erreur).__name__})"
        )
    return conclure(cible, base, ecrans, releves, bilan, lus, provenance, provenance_routes, notes)


def conclure(
    cible: Path,
    base: str,
    ecrans: dict[str, dict],
    releves: dict[str, dict],
    bilan: dict,
    lus: list[trace_parcours.Parcours],
    provenance: str,
    provenance_routes: str,
    notes: list[str],
) -> SortieAdaptateur:
    """Rapproche le relevé des gestes : un écran n est jugé que si rien n y manque."""
    elements: list[Element] = []
    exerces: set[str] = set()
    messages: dict[str, str] = {}
    detail: list[dict] = []
    non_releves: list[str] = []
    for cle_ecran, ecran in ecrans.items():
        releve = releves.get(cle_ecran)
        url = base + ecran["concret"]
        if releve is None or not releve["roles"]:
            motif = "; ".join(releve["motifs"]) if releve else "non relevé (plafond d écrans)"
            non_releves.append(f"{cle_ecran} ({motif})")
            detail.append({"ecran": cle_ecran, "url": url, "origines": ecran["origines"],
                           "statut": "non_releve", "motif": motif})
            continue
        actionnees = bilan["par_ecran"].get(cle_ecran, set())
        controles = []
        for controle in sorted(releve["controles"].values(), key=lambda c: c["cle"]):
            identifiant = f"controle:{cle_ecran}|{controle['cle']}"
            libelle = (
                f"{_NATURES.get(controle['nature'], controle['nature'])} "
                f"« {controle['libelle'] or 'sans libellé'} » ({controle['selecteur']}) de "
                f"l écran {cle_ecran}"
            )
            elements.append(Element(identifiant, PAN, libelle, url, provenance="produit"))
            actionne = controle["cle"] in actionnees
            if actionne:
                exerces.add(identifiant)
            else:
                repete = (
                    f" ; {controle['occurrences']} occurrences, aucune actionnée"
                    if controle["occurrences"] > 1 else ""
                )
                messages[identifiant] = (
                    f"{libelle} : jamais actionné par une étape de parcours (clic, saisie ou "
                    f"sélection){repete} — l écran {cle_ecran} n est pas jugé"
                )
            controles.append({**controle, "actionne": actionne})
        manquants = [
            {k: c[k] for k in ("cle", "nature", "selecteur", "libelle", "occurrences")}
            for c in controles if not c["actionne"]
        ]
        detail.append({
            "ecran": cle_ecran, "url": url, "origines": ecran["origines"],
            "statut": "non_juge" if manquants else "juge",
            "roles": releve["roles"], "controles": controles, "non_actionnes": manquants,
        })
    parcours = {
        "provenance": provenance,
        "archives": [p.source for p in lus],
        "gestes": sum(len(p.gestes) for p in lus),
        "gestes_rattaches": bilan["rattaches"],
        "par_geste": bilan["par_geste"],
        "sans_instantane": sum(p.sans_instantane for p in lus),
        "echoues": sum(p.echoues for p in lus),
        "sans_controle_vise": bilan["sans_cle"],
        "hors_cadre_principal": bilan["hors_cadre"],
        "au_dela_du_plafond": bilan["au_dela_du_plafond"],
        "origines_des_traces": sorted({_origine(u) for p in lus for u in p.ecrans} - {""}),
    }
    notes = [*notes, *_mentions(parcours, base, provenance_routes, non_releves)]
    juges = [d["ecran"] for d in detail if d["statut"] == "juge"]
    non_juges = [d["ecran"] for d in detail if d["statut"] == "non_juge"]
    if not elements:
        motif = (
            f"controles : aucun contrôle actionnable relevé sur {len(juges)} écran(s) relevé(s)"
            + (f", {len(non_releves)} écran(s) NON relevé(s)" if non_releves else "")
            + " — rien n est jugé"
        )
        if juges and not non_releves:
            return SortieAdaptateur(
                NOM, PAN, str(cible), "NA",
                non_juge=[*NON_JUGE, *notes, f"controles : SANS OBJET sur ce projet — {motif}"],
            )
        return _skip(cible, notes, motif)
    sortie = evaluer_surface(NOM, PAN, str(cible), elements, exerces, SEUIL, [*NON_JUGE, *notes])
    for finding in sortie.findings:
        if finding.id in messages:
            finding.message = messages[finding.id]
    if sortie.surface is not None:
        sortie.surface.update({
            "instance": base,
            "parcours": parcours,
            "ecrans_juges": juges,
            "ecrans_non_juges": non_juges,
            "ecrans_non_releves": [d["ecran"] for d in detail if d["statut"] == "non_releve"],
            "ecrans": detail,
        })
    return sortie


def _mentions(
    parcours: dict, base: str, provenance_routes: str, non_releves: list[str]
) -> list[str]:
    lignes = [
        f"controles : parcours mesuré — {parcours['provenance']} ; {parcours['gestes']} geste(s) "
        f"lu(s), {parcours['gestes_rattaches']} rattaché(s) à un contrôle d écran"
    ]
    if provenance_routes:
        lignes.append(f"controles : écrans de rendu lus depuis {provenance_routes}")
    if parcours["sans_instantane"]:
        lignes.append(
            f"controles : {parcours['sans_instantane']} geste(s) sans instantané marqué dans la "
            "trace — non rattachés, jamais devinés"
        )
    if parcours["hors_cadre_principal"]:
        lignes.append(
            f"controles : {parcours['hors_cadre_principal']} geste(s) dans un cadre imbriqué — "
            "rattachés à aucun écran"
        )
    if parcours["au_dela_du_plafond"]:
        lignes.append(
            f"controles : {parcours['au_dela_du_plafond']} geste(s) au-delà du plafond de "
            f"{PLAFOND_GESTES} — non rattachés"
        )
    origine = _origine(base)
    etrangeres = [o for o in parcours["origines_des_traces"] if o != origine]
    if etrangeres:
        lignes.append(
            f"controles : le parcours a tourné sur {', '.join(etrangeres)}, le relevé porte sur "
            f"{origine} — écrans rapprochés par leur chemin"
        )
    if non_releves:
        lignes.append(
            f"controles : {len(non_releves)} écran(s) NON relevé(s), donc non jugé(s) : "
            + " · ".join(non_releves[:12])
            + (f" … et {len(non_releves) - 12} autre(s)" if len(non_releves) > 12 else "")
        )
    return lignes

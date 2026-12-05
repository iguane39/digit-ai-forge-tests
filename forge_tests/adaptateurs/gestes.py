"""Adaptateur Gestes par famille — huit familles de tests du front, chacune exercée par un geste
joué en navigateur sur l instance servie (TF-3030 à TF-3037).

LE FAIT (inventaire mesuré du 02/12/2026, étude « Familles de tests du front »). Après les retours
de Produit-82, 8 familles de gestes n étaient exercées par AUCUN geste en navigateur, ni dans
forge-tests, ni dans forge-design, ni dans le socle de pages : le tri de colonnes (a3), la
pagination (a4), la double soumission (d2), l aller-retour de données avec persistance après
rechargement (e), les droits par rôle vus et actionnés (g), l état de chargement (h3), le lien
profond et l état porté par l adresse (h4), les formats régionaux et le changement de langue (i3).
Un tri qui ne trie pas, un bouton qui laisse doubler l envoi, une donnée perdue au rechargement
passaient donc tous les pans.

Ce que le pan fait, famille par famille, sur l instance SERVIE (`FORGE_TESTS_QUALIF_URL`, à défaut
`FORGE_TESTS_BASE_URL`) et sous la session du pan `qualif` :

  - **les écrans** : la racine, les routes d amorce (`FORGE_TESTS_QUALIF_ROUTES`), les écrans que
    les PARCOURS DU PRODUIT ont ouverts (archives de `FORGE_TESTS_PARCOURS_TRACES`, parcours Python
    de `FORGE_TESTS_PARCOURS_PYTHON` joué sous trace, TF-3028, suite e2e déjà jouée par l audit),
    puis les liens de ces écrans, jusqu au plafond ;
  - **la surface** de chaque famille, cherchée dans le DOM rendu de chaque écran (en-tête de colonne
    triable, commande « page suivante », formulaire d écriture, contrôle qui porte son état dans
    l adresse, sélecteur de langue, montants et dates, contrôle d une action que la matrice des
    droits interdit à un rôle, données chargées par une requête) ;
  - **le geste**, joué sur une page RECHARGÉE, et son effet constaté : un défaut est un constat
    nommé de la classe de la famille ;
  - **la lecture déclarée** de chaque famille au rapport (`surface.familles`) : exercée ou non, et
    pourquoi ; et ce que les parcours du produit en exercent eux-mêmes (`parcours_du_produit`).

Une famille dont la surface n est trouvée sur aucun écran n est PAS exercée : elle sort `SKIP` avec
son motif, jamais `PASS`. Un pan dont aucune famille n est exercée sort `SKIP`.

Trois gestes ÉCRIVENT sur l instance (d2, e, g actionné) : ils ne se jouent que si l instance est
déclarée modifiable, `FORGE_TESTS_GESTES_ECRITURE=1` — même frontière d environnement que les clics
du pan `qualif` (TF-0876). Sans elle, la famille est non exercée, et le rapport le dit.
"""

from __future__ import annotations

import contextlib
import os
import re
import unicodedata
import uuid
from collections import deque
from pathlib import Path
from urllib.parse import urljoin, urlparse

from forge_tests import classes, seuils, trace_parcours
from forge_tests.noyau import Element, Finding, SortieAdaptateur, evaluer_surface
from forge_tests.risque import coter

NOM, PAN = "gestes-familles", "gestes"
SEUIL = seuils.valeur("couverture_gestes_familles")

#: L instance accepte d être ÉCRITE par les gestes de double soumission, d aller-retour et d action
#: interdite. Absente : ces trois familles ne sont pas exercées, et le rapport le dit.
VARIABLE_ECRITURE = "FORGE_TESTS_GESTES_ECRITURE"
#: Nombre maximal d écrans visités (défaut ci-dessous) ; au-delà, le rapport le dit.
VARIABLE_PLAFOND = "FORGE_TESTS_GESTES_PLAFOND"
PLAFOND_ECRANS = 15
#: Gestes de parcours classés par famille ; au-delà, le compte se dit à côté.
PLAFOND_GESTES = 400
#: Candidats essayés par écran pour trouver un contrôle qui porte son état dans l adresse.
PLAFOND_CANDIDATS_ADRESSE = 6
#: Laissé au DOM pour réagir à un geste (même ordre que l attente d effet du pan qualif, TF-0876).
ATTENTE_MS = 600
#: Fenêtre où l on compte les écritures après un double clic.
FENETRE_ENVOIS_MS = 1500
#: Durée pendant laquelle les requêtes de données sont retenues pour observer l état de chargement.
RETENUE_CHARGEMENT_MS = 900

POUR_COUVRIR = (
    "servir une instance PEUPLÉE (FORGE_TESTS_QUALIF_URL, à défaut FORGE_TESTS_BASE_URL) dont les "
    "écrans portent la surface de chaque famille (table à en-têtes triables, pagination, "
    "formulaire, données chargées, état dans l adresse, montants et dates, sélecteur de langue), "
    "atteignables depuis la racine, les routes d amorce ou les parcours du produit ; déclarer "
    "FORGE_TESTS_GESTES_ECRITURE=1 sur une instance dont on accepte qu elle soit écrite (double "
    "soumission, aller-retour, action interdite) ; pour les droits par rôle, une matrice "
    "forge/matrice-droits.json et une session par rôle (FORGE_TESTS_QUALIF_STORAGE_STATES)"
)

CHAPITRES = (
    {"code": "F10", "famille": "fonctionnel", "titre": "Gestes joués par famille",
     "decoupe": "ecran", "axe_cas": "unitaire"},
)

CHAMPS_REQUIS = ("FORGE_TESTS_QUALIF_URL", VARIABLE_ECRITURE)
CHAMPS_REQUIS_INSTANCE = ("FORGE_TESTS_QUALIF_URL",)

#: Les huit familles : code de l inventaire du 02/12/2026, ticket, titre, geste d écriture ou non,
#: classe du constat.
FAMILLES: dict[str, dict] = {
    "a3": {"ticket": "TF-3030", "titre": "tri de colonnes", "ecriture": False,
           "classe": classes.TRI_SANS_EFFET},
    "a4": {"ticket": "TF-3031", "titre": "pagination", "ecriture": False,
           "classe": classes.PAGINATION_SANS_EFFET},
    "d2": {"ticket": "TF-3032", "titre": "double soumission d un formulaire", "ecriture": True,
           "classe": classes.DOUBLE_SOUMISSION_ACCEPTEE},
    "e": {"ticket": "TF-3033", "titre": "aller-retour de données avec persistance après "
          "rechargement", "ecriture": True, "classe": classes.DONNEE_PERDUE_AU_RECHARGEMENT},
    "g": {"ticket": "TF-3034", "titre": "droits par rôle vus et actionnés", "ecriture": True,
          "classe": classes.ACTION_INTERDITE_ACCOMPLIE},
    "h3": {"ticket": "TF-3035", "titre": "état de chargement", "ecriture": False,
           "classe": classes.CHARGEMENT_SANS_ETAT},
    "h4": {"ticket": "TF-3036", "titre": "lien profond et état porté par l adresse",
           "ecriture": False, "classe": classes.ETAT_D_ADRESSE_NON_RELU},
    "i3": {"ticket": "TF-3037", "titre": "formats régionaux et changement de langue",
           "ecriture": False, "classe": classes.FORMAT_CONTRAIRE_A_LA_LANGUE},
}

NON_JUGE = [
    "gestes : une famille se cherche dans le DOM rendu des écrans visités (racine, routes "
    "d amorce, écrans des parcours du produit, puis leurs liens, jusqu au plafond) ; une surface "
    "qui n apparaît qu après un geste (fenêtre, onglet replié) ou sur un écran non atteint n est "
    "pas trouvée, et la famille sort non exercée, jamais réussie",
    "gestes : hors droits par rôle, les gestes se jouent sous la PREMIÈRE session déclarée ; ce "
    "qu un autre rôle voit des sept autres familles n est pas joué",
    "gestes : le tri se juge sur les valeurs RENDUES de la colonne (nombre, date jj/mm/aaaa ou "
    "aaaa-mm-jj, sinon texte sans accents ni casse) ; un ordre métier propre au produit (statut, "
    "priorité) n est pas reconnu, et une colonne de moins de trois valeurs distinctes n est pas "
    "jugée",
    "gestes : la pagination se juge sur les lignes du plus grand tableau ou de la plus longue "
    "liste de l écran ; une page suivante qui recharge les mêmes lignes est un constat, l ordre et "
    "la complétude des pages ne sont pas jugés",
    "gestes : la double soumission compte les requêtes d écriture (POST, PUT, PATCH, DELETE) qui "
    "suivent un double clic sur le bouton d envoi ; un formulaire de connexion, de recherche ou en "
    "GET n est pas joué, et un double envoi absorbé par le serveur (idempotence) n est pas vu",
    "gestes : l aller-retour écrit une valeur marquée dans le premier champ de texte, l envoie, "
    "puis recharge l écran par une navigation GET ; une donnée créée qui ne s affiche pas sur "
    "l écran d envoi n est pas suivie ailleurs, et la valeur écrite reste sur l instance (nommée "
    "au rapport)",
    "gestes : les droits par rôle se jouent sur les actions que forge/matrice-droits.json interdit "
    "à un rôle (code 401, 403 ou 404) ; un contrôle s y rattache par sa cible statique (méthode et "
    "adresse) ou par son libellé, et un contrôle à gestionnaire JavaScript au libellé différent "
    "n est pas rattaché",
    "gestes : l état de chargement s observe en retenant les requêtes de données (xhr, fetch) du "
    "chargement de l écran ; un écran rendu côté serveur, sans requête de données, n a pas d état "
    "de chargement à juger",
    "gestes : l état porté par l adresse se cherche parmi les onglets, listes, liens « ? » ou "
    "« # » et boutons à bascule de l écran ; un état gardé ailleurs (stockage local, mémoire) "
    "n est pas un défaut, seul un état écrit dans l adresse et non relu au chargement l est",
    "gestes : les formats régionaux se jugent sur les montants (avec devise), les pourcentages et "
    "les dates de l écran, contre la langue du document (`html lang`) ; un nombre sans unité n est "
    "pas jugé, et une langue hors des tables du pan n est pas jugée",
    "gestes : la lecture des parcours du produit classe chaque geste de la trace par la famille "
    "de l élément visé ; le rechargement (e), la session (g) et l attente (h3) ne s y lisent pas",
]

_DECIMALE_VIRGULE = frozenset(
    {"fr", "de", "es", "it", "pt", "nl", "da", "fi", "sv", "nb", "no", "pl", "cs", "ru", "tr"}
)
_DECIMALE_POINT = frozenset({"en", "ja", "zh", "ko", "he", "th"})
_MOIS_EN = ("january|february|march|april|may|june|july|august|september|october|november|"
            "december")
_MOIS_FR = ("janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|septembre|octobre|"
            "novembre|décembre|decembre")
_NOMBRE = r"\d[\d   ,.]*\d|\d"
_MONTANT = re.compile(
    rf"(?:(?:€|\$|£)\s?(?:{_NOMBRE}))|(?:(?:{_NOMBRE})\s?(?:€|EUR\b|USD\b|CHF\b|\$|£|%))"
)
_DATE_US = re.compile(r"\b(0?[1-9]|1[0-2])/(1[3-9]|2\d|3[01])/(\d{4})\b")
_DATE_EN_LONGUE = re.compile(rf"\b(?:{_MOIS_EN})\s+\d{{1,2}},\s+\d{{4}}\b", re.IGNORECASE)
_DATE_FR_LONGUE = re.compile(rf"\b\d{{1,2}}(?:er)?\s+(?:{_MOIS_FR})\s+\d{{4}}\b", re.IGNORECASE)

# --- JavaScript ---------------------------------------------------------------------------------
# Les mêmes aides servent le relevé d un écran servi et la lecture d un instantané de parcours :
# une seule définition de chaque surface, donc aucune dérive entre ce qui est joué et ce qui est lu.
_JS_AIDES = r"""
  const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();
  const court = (s, n) => {
    s = norm(s); n = n || 60; return s.length > n ? s.slice(0, n - 1) + '…' : s;
  };
  const tag = (el) => el.tagName.toLowerCase();
  const echapper = (v) => (window.CSS && CSS.escape) ? CSS.escape(v) : String(v);
  const visible = (el) => {
    if (!el || !el.getClientRects || !el.getClientRects().length) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none';
  };
  const actif = (el) => !el.disabled && el.getAttribute('aria-disabled') !== 'true';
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
  const selecteurDe = (n) => {
    if (n.id) return '#' + echapper(n.id);
    const f = n.getAttribute('data-fonctionnalite');
    if (f) return '[data-fonctionnalite=' + JSON.stringify(f) + ']';
    return chemin(n);
  };
  const libelleDe = (el) => court(el.getAttribute('aria-label') || el.innerText || el.textContent
    || el.getAttribute('value') || el.getAttribute('title') || '', 50);
  const langueDoc = () => (document.documentElement.getAttribute('lang') || '')
    .toLowerCase().slice(0, 2);
  const NOMS_LANGUES = {en: 'en', english: 'en', anglais: 'en', fr: 'fr', 'français': 'fr',
    francais: 'fr', french: 'fr', de: 'de', deutsch: 'de', allemand: 'de', es: 'es',
    'español': 'es', espanol: 'es', espagnol: 'es', it: 'it', italiano: 'it', italien: 'it',
    nl: 'nl', nederlands: 'nl', pt: 'pt', 'português': 'pt', portugais: 'pt'};
  const codeLangue = (el) => {
    const attribut = (el.getAttribute('hreflang') || el.getAttribute('lang') || '').toLowerCase();
    if (attribut) return attribut.slice(0, 2);
    return NOMS_LANGUES[norm(el.innerText || el.textContent).toLowerCase()] || '';
  };
  const enteteTriable = (th) => !!th && (th.hasAttribute('aria-sort')
    || !!th.querySelector('button, a[href], [role=button]') || th.hasAttribute('data-sort')
    || th.hasAttribute('data-tri') || th.hasAttribute('data-sortable')
    || /(^|[\s_-])(sort|sortable|tri|triable)([\s_-]|$)/i.test(th.className || ''));
  const PAGINATION = 'nav, [role=navigation], [class*=pagination i], [aria-label*=pagination i], '
    + '[aria-label*=page i]';
  const SUIVANT = /^(suivant|suivante|page suivante|next|next page|›|»|→)$/i;
  const estSuivant = (el) => {
    if (el.matches('a[rel~=next]')) return true;
    const t = norm(el.getAttribute('aria-label') || el.innerText || el.textContent).toLowerCase();
    if (SUIVANT.test(t) || /page suivante|next page/.test(t)) return true;
    const zone = el.closest(PAGINATION);
    if (!zone) return false;
    const courante = zone.querySelector('[aria-current=page]');
    const n = courante ? parseInt(norm(courante.textContent), 10) : NaN;
    return Number.isFinite(n) && norm(el.textContent) === String(n + 1);
  };
  const formulaireEcrit = (f) => {
    const methode = (f.getAttribute('method') || '').toLowerCase();
    if (methode === 'get' || methode === 'dialog') return false;
    if (f.getAttribute('role') === 'search' || f.closest('[role=search], search')) return false;
    if (f.querySelector('input[type=password], input[type=search], input[name=q]')) return false;
    return true;
  };
  const boutonEnvoi = (f) => {
    const dedans = Array.from(f.querySelectorAll('button, input[type=submit], input[type=image]'));
    const dehors = f.id ? Array.from(document.querySelectorAll('[form="' + f.id + '"]')) : [];
    return dedans.concat(dehors).find((b) => visible(b) && (b.tagName !== 'BUTTON'
      || (b.getAttribute('type') || 'submit').toLowerCase() === 'submit')) || null;
  };
  const etatAdresse = (el) => {
    if (el.matches('[role=tab]')) return 'clic';
    if (el.matches('select')) return el.options.length >= 2 ? 'liste' : '';
    if (el.matches('a[href^="?"]')) return 'clic';
    if (el.matches('a[href^="#"]')) {
      const h = el.getAttribute('href');
      return h.length > 1 && !h.startsWith('#/') ? 'clic' : '';
    }
    if (el.matches('button[aria-pressed]')) return 'clic';
    return '';
  };
"""

_JS_RELEVE = "() => {" + _JS_AIDES + r"""
  const r = {a3: [], a4: [], formulaires: [], h4: [], i3: {langue: langueDoc(), bascules: []}};
  const lignesDe = (table) => Array.from(table.querySelectorAll('tr'))
    .filter((tr) => !tr.closest('thead') && tr.querySelector('td') && visible(tr));
  for (const table of Array.from(document.querySelectorAll('table')).filter(visible)) {
    const lignes = lignesDe(table);
    if (lignes.length < 3) continue;
    const entetes = Array.from(table.querySelectorAll('th, [role=columnheader]'))
      .filter((th) => !th.closest('tbody') || th.parentElement === table.querySelector('tr'));
    for (const th of entetes) {
      if (!visible(th) || !enteteTriable(th)) continue;
      const declencheur = th.querySelector('button, a[href], [role=button]') || th;
      r.a3.push({sel: selecteurDe(declencheur), table: selecteurDe(table),
        colonne: Array.from(th.parentElement.children).indexOf(th),
        libelle: court(th.innerText || th.textContent, 40), lignes: lignes.length});
    }
  }
  for (const el of document.querySelectorAll('a[href], button, [role=button]')) {
    if (visible(el) && actif(el) && estSuivant(el)) {
      r.a4.push({sel: selecteurDe(el), libelle: libelleDe(el)});
      break;
    }
  }
  for (const f of document.querySelectorAll('form')) {
    if (!visible(f) || !formulaireEcrit(f)) continue;
    const bouton = boutonEnvoi(f);
    if (!bouton) continue;
    const texte = Array.from(f.querySelectorAll('input:not([type]), input[type=text], textarea'))
      .find((c) => visible(c) && !c.readOnly && !c.disabled);
    r.formulaires.push({sel: selecteurDe(f), bouton: selecteurDe(bouton),
      libelle: libelleDe(bouton), texte: texte ? selecteurDe(texte) : null,
      methode: (f.getAttribute('method') || '(script)').toLowerCase()});
  }
  const candidats = Array.from(document.querySelectorAll(
    '[role=tab]:not([aria-selected=true]), select, a[href^="?"], a[href^="#"], '
    + 'button[aria-pressed=false]'));
  for (const el of candidats) {
    const type = etatAdresse(el);
    if (!type || !visible(el) || !actif(el) || el.closest('form')) continue;
    r.h4.push({sel: selecteurDe(el), type, libelle: libelleDe(el)});
  }
  const langue = langueDoc();
  for (const el of document.querySelectorAll('a[href], button, [role=button], [role=menuitem]')) {
    if (!visible(el) || !actif(el)) continue;
    const code = codeLangue(el);
    if (code && code !== langue) r.i3.bascules.push({sel: selecteurDe(el), type: 'clic', code,
      libelle: libelleDe(el)});
  }
  for (const s of document.querySelectorAll('select')) {
    if (!visible(s)) continue;
    const codes = Array.from(s.options).map((o) => (o.getAttribute('lang') || '').slice(0, 2)
      || NOMS_LANGUES[norm(o.textContent).toLowerCase()]
      || NOMS_LANGUES[(o.value || '').toLowerCase()] || '');
    if (codes.length < 2 || codes.some((c) => !c)) continue;
    const i = codes.findIndex((c) => c !== langue);
    if (i >= 0) r.i3.bascules.push({sel: selecteurDe(s), type: 'liste', index: i, code: codes[i],
      libelle: libelleDe(s)});
  }
  return r;
}"""

# Lecture d un instantané de parcours : les familles du ou des éléments que Playwright a marqués.
_JS_FAMILLES_DU_GESTE = "() => {" + _JS_AIDES + r"""
  const familles = new Set();
  for (const marque of document.querySelectorAll('[__playwright_target__]')) {
    const th = marque.closest('th, [role=columnheader]');
    if (th && enteteTriable(th)) familles.add('a3');
    const action = marque.closest('a[href], button, [role=button]');
    if (action && estSuivant(action)) familles.add('a4');
    const f = marque.closest('form');
    if (f && formulaireEcrit(f)) familles.add('formulaire');
    for (let x = marque; x && x.nodeType === 1; x = x.parentElement) {
      if (etatAdresse(x) && !x.closest('form')) { familles.add('h4'); break; }
    }
    const lien = marque.closest('a[href], button, [role=button], [role=menuitem], select');
    if (lien && codeLangue(lien) && codeLangue(lien) !== langueDoc()) familles.add('i3');
  }
  return Array.from(familles);
}"""

_JS_COLONNE = "(args) => {" + _JS_AIDES + r"""
  const [selTable, colonne] = args;
  const table = document.querySelector(selTable);
  if (!table) return null;
  return Array.from(table.querySelectorAll('tr'))
    .filter((tr) => !tr.closest('thead') && tr.querySelector('td'))
    .map((tr) => {
      const c = tr.children[colonne]; return c ? norm(c.innerText || c.textContent) : '';
    });
}"""

# Les lignes qui disent le contenu d un écran : le plus grand tableau, sinon la plus longue liste
# hors navigation.
_JS_LIGNES = "() => {" + _JS_AIDES + r"""
  let meilleures = [];
  for (const table of document.querySelectorAll('table')) {
    const l = Array.from(table.querySelectorAll('tr'))
      .filter((tr) => !tr.closest('thead') && tr.querySelector('td') && visible(tr));
    if (l.length > meilleures.length) meilleures = l;
  }
  if (!meilleures.length) {
    for (const liste of document.querySelectorAll('ul, ol, [role=list]')) {
      if (liste.closest('nav, header, footer, [role=navigation]')) continue;
      const l = Array.from(liste.children).filter(visible);
      if (l.length > meilleures.length) meilleures = l;
    }
  }
  return meilleures.slice(0, 100).map((x) => norm(x.innerText || x.textContent));
}"""

_JS_ETAT_VU = "() => {" + _JS_AIDES + r"""
  const indices = [];
  document.querySelectorAll('[aria-selected=true], [aria-current]:not([aria-current=false]), '
    + '[aria-pressed=true]').forEach((x) => { if (visible(x)) indices.push(norm(x.textContent)); });
  document.querySelectorAll('select').forEach((s) => {
    const o = s.options[s.selectedIndex];
    if (o && visible(s)) indices.push('liste:' + norm(o.textContent));
  });
  return indices;
}"""

_JS_CHARGEMENT = "() => {" + _JS_AIDES + r"""
  const indicateurs = [];
  const INDICATEUR = /(spinner|loader|loading|chargement|skeleton|squelette)/i;
  const DIT_CHARGER = /charg|loading|patient|en cours/i;
  for (const el of document.querySelectorAll('body *')) {
    if (!visible(el)) continue;
    const texte = norm(el.innerText || el.textContent);
    // Une classe ou un identifiant « chargement » ne suffit pas : la zone d état qui, une fois les
    // données reçues, dit « 3 commandes » garde souvent son nom (faux positif du banc vert).
    if (el.matches('[aria-busy=true], [role=progressbar], progress')
        || (INDICATEUR.test((el.getAttribute('class') || '') + ' ' + (el.id || ''))
          && (!texte || DIT_CHARGER.test(texte)))
        || (el.matches('[role=status], [aria-live]') && DIT_CHARGER.test(texte))
        || (el.children.length === 0 && /^(chargement|loading)\b/i.test(texte))) {
      indicateurs.push(court(texte || tag(el), 40));
    }
  }
  const corps = norm(document.body ? document.body.innerText : '');
  const VIDE = new RegExp('\\b(aucun[e]?\\s+[^.\\n]{0,40}|rien à afficher|liste vide|'
    + 'no (data|results|items)[^.\\n]{0,20}|empty)\\b', 'i');
  const vide = corps.match(VIDE);
  return {indicateurs: indicateurs.slice(0, 5), vide: vide ? court(vide[0], 60) : null};
}"""

_JS_ACTIONS = "() => {" + _JS_AIDES + r"""
  const sortie = [];
  const ACTIONNABLES = 'a[href], button, input[type=submit], input[type=button], [role=button]';
  for (const el of document.querySelectorAll(ACTIONNABLES)) {
    if (!visible(el) || !actif(el)) continue;
    let methode = null, adresse = null;
    const t = tag(el);
    if (t === 'a') { methode = 'GET'; adresse = el.href; }
    else {
      const form = el.form || el.closest('form');
      const type = (el.getAttribute('type') || (t === 'button' ? 'submit' : '')).toLowerCase();
      if ((type === 'submit' || type === 'image') && (form || el.hasAttribute('formaction'))) {
        methode = (el.getAttribute('formmethod') || (form && form.getAttribute('method'))
          || 'get').toUpperCase();
        adresse = el.hasAttribute('formaction') ? el.formAction : (form ? form.action : null);
      }
    }
    sortie.push({sel: selecteurDe(el), libelle: libelleDe(el), methode, adresse});
    if (sortie.length >= 200) break;
  }
  return sortie;
}"""

_JS_CHAMPS = "(selForm) => {" + _JS_AIDES + r"""
  const f = document.querySelector(selForm);
  if (!f) return [];
  return Array.from(f.querySelectorAll('input, textarea, select'))
    .filter((c) => visible(c) && !c.disabled && !c.readOnly
      && !['hidden', 'submit', 'button', 'image', 'reset', 'file']
        .includes((c.type || '').toLowerCase()))
    .map((c) => ({sel: selecteurDe(c), type: (c.type || tag(c)).toLowerCase(), tag: tag(c),
      requis: c.required, vide: !c.value, options: tag(c) === 'select' ? c.options.length : 0}));
}"""

_JS_COMPTEUR_ENVOIS = r"""(selForm) => {
  const f = document.querySelector(selForm);
  window.__forgeTestsEnvois = 0;
  if (f) f.addEventListener('submit', () => { window.__forgeTestsEnvois += 1; }, true);
}"""


# --- Jugements purs (testables sans navigateur) ---------------------------------------------------


def _sans_accents(texte: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", texte) if not unicodedata.combining(c)
    )


def nombre(texte: str) -> float | None:
    """La valeur d un nombre rendu (« 1 315,40 € », « 1,315.40 », « 12 % »), ou None."""
    brut = re.sub(r"[\s  €$£%]|EUR|USD|CHF", "", texte.strip())
    if not re.fullmatch(r"[-+]?[\d.,]*\d[\d.,]*", brut or ""):
        return None
    if "," in brut and "." in brut:
        decimale = "," if brut.rfind(",") > brut.rfind(".") else "."
        brut = brut.replace("." if decimale == "," else ",", "").replace(decimale, ".")
    elif "," in brut:
        brut = brut.replace(",", "") if re.fullmatch(r"[-+]?\d{1,3}(,\d{3})+", brut) else (
            brut.replace(",", ".")
        )
    elif re.fullmatch(r"[-+]?\d{1,3}(\.\d{3}){2,}", brut):
        brut = brut.replace(".", "")
    try:
        return float(brut)
    except ValueError:
        return None


def _cle_de_tri(texte: str) -> tuple:
    t = texte.strip()
    date = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", t)
    if date:
        return (1, (int(date[3]), int(date[2]), int(date[1])))
    date = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t)
    if date:
        return (1, (int(date[1]), int(date[2]), int(date[3])))
    valeur = nombre(t)
    if valeur is not None:
        return (0, valeur)
    return (2, _sans_accents(t).casefold())


def ordre(valeurs: list[str]) -> str | None:
    """« croissant », « decroissant », ou None quand la colonne n est triée dans aucun sens."""
    cles = [_cle_de_tri(v) for v in valeurs]
    if len({c[0] for c in cles}) > 1:
        cles = [(2, _sans_accents(v.strip()).casefold()) for v in valeurs]
    if all(a <= b for a, b in zip(cles, cles[1:], strict=False)):
        return "croissant"
    if all(a >= b for a, b in zip(cles, cles[1:], strict=False)):
        return "decroissant"
    return None


def juger_tri(avant: list[str], apres: list[list[str]]) -> tuple[str, str]:
    """(verdict, motif) d un tri : « juge », « defaut » ou « non_juge ».

    `apres` porte la colonne relue après chaque clic sur l en-tête (un ou deux clics).
    """
    if len(set(avant)) < 3:
        return "non_juge", f"moins de trois valeurs distinctes dans la colonne ({len(set(avant))})"
    for colonne in apres:
        if sorted(colonne) != sorted(avant):
            return "defaut", (
                f"le tri perd ou duplique des lignes : {len(avant)} valeur(s) avant le clic, "
                f"{len(colonne)} après, et elles ne sont plus les mêmes"
            )
    sens = [ordre(colonne) for colonne in apres]
    if any(s is not None and colonne != avant for s, colonne in zip(sens, apres, strict=False)):
        return "juge", "la colonne est triée après le clic"
    if ordre(avant) is not None and any(s is not None for s in sens):
        return "non_juge", "la colonne était déjà triée et le clic ne l a pas réordonnée"
    lus = " · ".join(apres[-1][:5])
    return "defaut", (
        f"tri qui ne trie pas : après {len(apres)} clic(s) sur l en-tête, la colonne n est triée "
        f"dans aucun sens ({lus}{' …' if len(apres[-1]) > 5 else ''})"
    )


def fautes_de_format(texte: str, langue: str) -> list[str]:
    """Les montants, pourcentages et dates du texte écrits contre la langue du document."""
    langue = (langue or "")[:2].lower()
    fautes: list[str] = []
    if langue in _DECIMALE_VIRGULE or langue in _DECIMALE_POINT:
        for trouve in _MONTANT.finditer(texte):
            jeton = trouve.group(0).strip()
            chiffres = re.sub(r"[^\d.,]", "", jeton)
            virgule_fautive = langue in _DECIMALE_VIRGULE and (
                re.search(r"\.\d{1,2}$", chiffres) or re.search(r",\d{3}\.", chiffres)
            )
            point_fautif = langue in _DECIMALE_POINT and (
                re.search(r",\d{1,2}$", chiffres) or re.search(r"\.\d{3},", chiffres)
            )
            if virgule_fautive or point_fautif:
                fautes.append(jeton)
    if langue in _DECIMALE_VIRGULE and langue != "en":
        fautes.extend(m.group(0) for m in _DATE_US.finditer(texte))
        if langue == "fr":
            fautes.extend(m.group(0) for m in _DATE_EN_LONGUE.finditer(texte))
    if langue == "en":
        fautes.extend(m.group(0) for m in _DATE_FR_LONGUE.finditer(texte))
    return list(dict.fromkeys(fautes))


def _formats_lisibles(texte: str) -> bool:
    """Le texte porte-t-il un montant, un pourcentage ou une date que la langue peut juger ?"""
    return bool(
        _MONTANT.search(texte) or _DATE_US.search(texte) or _DATE_EN_LONGUE.search(texte)
        or _DATE_FR_LONGUE.search(texte)
    )


def _motif_route(route: str) -> re.Pattern[str]:
    """La route d une action de la matrice (`/api/x/{id}`) en expression sur un chemin."""
    morceaux = re.split(r"\{[^}]*\}", route.rstrip("/") or "/")
    return re.compile("^" + "[^/]+".join(re.escape(m) for m in morceaux) + "/?$")


def _norme_libelle(texte: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _sans_accents(texte).casefold()).strip()


# --- Configuration et écrans ---------------------------------------------------------------------


def ecriture_declaree() -> bool:
    return (os.environ.get(VARIABLE_ECRITURE) or "").strip().lower() in ("1", "oui", "true")


def _plafond() -> int:
    brut = (os.environ.get(VARIABLE_PLAFOND) or "").strip()
    return int(brut) if brut.isdigit() and int(brut) > 0 else PLAFOND_ECRANS


def _chemin(url: str, base: str) -> str | None:
    """Le chemin interne d une adresse (requête et ancre retirées), ou None hors de l instance."""
    if url.startswith(("mailto:", "tel:", "javascript:", "data:")):
        return None
    absolu = urljoin(base + "/", url)
    depart, arrivee = urlparse(base), urlparse(absolu)
    if (arrivee.scheme, arrivee.netloc) != (depart.scheme, depart.netloc):
        return None
    return (arrivee.path or "/").rstrip("/") or "/"


def _chemin_de_parcours(url: str) -> str | None:
    """Un écran ouvert par le parcours, rapproché par son CHEMIN (le parcours peut avoir tourné sur
    une autre instance que celle du jeu, comme pour le pan `controles`)."""
    morceaux = urlparse(url)
    if morceaux.scheme not in ("http", "https"):
        return None
    return (morceaux.path or "/").rstrip("/") or "/"


def parcours_disponibles(cible: Path) -> tuple[list[trace_parcours.Parcours], str, list[str]]:
    """Les parcours DU PRODUIT déjà lisibles, sans rejouer sa suite JavaScript (TF-3028).

    Archives déclarées, parcours Python déclaré (joué une fois par audit, sous trace) et suite e2e
    déjà jouée par cet audit : la même provenance que le pan `controles`, moins le rejeu de la
    suite, que ce pan ne déclenche jamais.
    """
    from forge_tests import execution, parcours_python
    from forge_tests.adaptateurs.controles import VARIABLE_TRACES

    notes: list[str] = []
    brut = (os.environ.get(VARIABLE_TRACES) or "").strip()
    chemins = []
    for morceau in brut.split(","):
        if morceau.strip():
            chemin = Path(morceau.strip())
            chemins.append(chemin if chemin.is_absolute() else Path(cible) / chemin)
    declarees = trace_parcours.archives(chemins) if chemins else []
    joue = parcours_python.jouer(cible)
    jouees = joue.archives if joue is not None else []
    if joue is not None and joue.motif:
        notes.append(f"gestes : parcours Python non lu — {joue.motif.removeprefix('controles : ')}")
    e2e = execution.traces_du_parcours(cible) or []
    archives = list(dict.fromkeys([*declarees, *jouees, *e2e]))
    origines = []
    if declarees:
        origines.append(f"archives déclarées par {VARIABLE_TRACES} ({len(declarees)})")
    if jouees:
        origines.append(f"parcours Python déclaré par {parcours_python.VARIABLE} ({len(jouees)})")
    if e2e:
        origines.append(f"suite e2e jouée par cet audit ({len(e2e)})")
    lus = [trace_parcours.lire(a) for a in archives]
    notes.extend(
        f"gestes : archive de parcours {p.source} non lue — {p.illisible}"
        for p in lus
        if p.illisible
    )
    return [p for p in lus if not p.illisible], ", plus ".join(origines), notes


def _visiter(
    page, base: str, departs: list[str], plafond: int, controles  # noqa: ANN001
) -> tuple[dict, list[str]]:
    """Écrans atteints depuis les départs (liens suivis), avec la surface relevée sur chacun."""
    from forge_tests.adaptateurs.qualif import _JS_LIENS

    a_visiter = deque(departs)
    vus: set[str] = set()
    ecrans: dict[str, dict] = {}
    notes: list[str] = []
    donnees: list[str] = []

    def noter(requete) -> None:  # noqa: ANN001
        if requete.resource_type in ("xhr", "fetch"):
            donnees.append(requete.url)

    page.on("request", noter)
    while a_visiter and len(vus) < plafond:
        route = a_visiter.popleft()
        if route in vus:
            continue
        vus.add(route)
        donnees.clear()
        obstacle = controles.ouvrir_ecran(page, base, route)
        if obstacle is not None:
            notes.append(f"gestes : écran {route} non lu — {obstacle}")
            continue
        try:
            ecrans[route] = page.evaluate(_JS_RELEVE)
            # Ce que le geste de chaque famille lit sans recharger : les requêtes de données du
            # chargement (h3) et le texte rendu (montants et dates, i3).
            ecrans[route]["requetes_de_donnees"] = len(donnees)
            ecrans[route]["texte"] = (page.inner_text("body") or "")[:50000]
            for href in page.evaluate(_JS_LIENS):
                suivant = _chemin(href or "", base)
                if suivant is not None and suivant not in vus:
                    a_visiter.append(suivant)
        except Exception as erreur:  # noqa: BLE001 — un écran illisible se DÉCLARE
            notes.append(f"gestes : écran {route} non relevé ({type(erreur).__name__})")
    page.remove_listener("request", noter)
    restants = [r for r in dict.fromkeys(a_visiter) if r not in vus]
    if restants:
        notes.append(
            f"gestes : plafond de {plafond} écrans atteint — {len(restants)} écran(s) non "
            f"visité(s) ({', '.join(restants[:8])}{' …' if len(restants) > 8 else ''}) ; "
            f"{VARIABLE_PLAFOND} le relève"
        )
    return ecrans, notes


# --- Les gestes ----------------------------------------------------------------------------------
# Chaque geste rend une liste de cas : {"famille", "ecran", "cle", "libelle", "joue": bool,
# "defaut": str | None, "severite", "motif", "classe"}. « joue » = le geste a été mené à son terme
# et son effet constaté ; un geste injouable sur une surface trouvée reste NON joué, et se nomme.


def _cas(famille: str, ecran: str, cle: str, libelle: str, **reste: object) -> dict:
    return {"famille": famille, "ecran": ecran, "cle": cle, "libelle": libelle, "joue": False,
            "defaut": None, "severite": "bloquant", "motif": "", "classe": None, **reste}


def _attendre(page) -> None:  # noqa: ANN001
    with contextlib.suppress(Exception):
        page.wait_for_load_state("networkidle", timeout=10000)
    page.wait_for_timeout(ATTENTE_MS)


def jouer_tri(page, base: str, ecran: str, surface: dict, controles) -> dict:  # noqa: ANN001
    cas = _cas("a3", ecran, f"{surface['table']}|colonne {surface['colonne'] + 1}",
               f"en-tête « {surface['libelle']} » ({surface['sel']})")
    obstacle = controles.ouvrir_ecran(page, base, ecran)
    if obstacle is not None:
        return {**cas, "motif": obstacle}
    try:
        avant = page.evaluate(_JS_COLONNE, [surface["table"], surface["colonne"]]) or []
        apres: list[list[str]] = []
        for _ in range(2):
            page.locator(surface["sel"]).first.click(timeout=5000)
            _attendre(page)
            apres.append(page.evaluate(_JS_COLONNE, [surface["table"], surface["colonne"]]) or [])
            if ordre(apres[-1]) is not None and apres[-1] != avant:
                break
    except Exception as erreur:  # noqa: BLE001
        return {**cas, "motif": f"clic sur l en-tête injouable ({type(erreur).__name__})"}
    verdict, motif = juger_tri(avant, apres)
    if verdict == "non_juge":
        return {**cas, "motif": motif, "non_jugeable": True}
    return {**cas, "joue": True, "motif": motif, "defaut": motif if verdict == "defaut" else None}


def jouer_pagination(page, base: str, ecran: str, surface: dict, controles) -> dict:  # noqa: ANN001
    cas = _cas("a4", ecran, surface["sel"], f"commande « {surface['libelle']} » ({surface['sel']})")
    obstacle = controles.ouvrir_ecran(page, base, ecran)
    if obstacle is not None:
        return {**cas, "motif": obstacle}
    try:
        avant = page.evaluate(_JS_LIGNES) or []
        url_avant = page.url
        page.locator(surface["sel"]).first.click(timeout=5000)
        _attendre(page)
        apres = page.evaluate(_JS_LIGNES) or []
    except Exception as erreur:  # noqa: BLE001
        return {**cas, "motif": f"clic sur la page suivante injouable ({type(erreur).__name__})"}
    if not avant:
        return {**cas, "motif": "aucune ligne lue sur l écran avant le changement de page",
                "non_jugeable": True}
    if apres == avant:
        adresse = "l adresse a changé" if page.url != url_avant else "l adresse n a pas changé"
        return {**cas, "joue": True, "defaut": (
            f"pagination qui ne change pas de page : après le clic sur « {surface['libelle']} », "
            f"les {len(avant)} ligne(s) affichées sont les mêmes ({adresse}) — première : "
            f"« {avant[0][:60]} »"
        )}
    return {**cas, "joue": True, "motif": f"{len(avant)} ligne(s) avant, {len(apres)} après"}


def _remplir(page, formulaire: dict, marqueur: str | None) -> None:  # noqa: ANN001
    """Remplit les champs vides du formulaire de valeurs plausibles ; le marqueur va au premier
    champ de texte quand il est demandé."""
    valeurs = {"email": "essai@example.com", "number": "1", "tel": "0102030405",
               "url": "https://example.com", "date": "2026-12-05", "month": "2026-12",
               "time": "12:00", "datetime-local": "2026-12-05T12:00"}
    for champ in page.evaluate(_JS_CHAMPS, formulaire["sel"]) or []:
        locator = page.locator(champ["sel"]).first
        if marqueur and champ["sel"] == formulaire.get("texte"):
            locator.fill(marqueur, timeout=5000)
        elif champ["tag"] == "select":
            if champ["options"] > 1 and champ["requis"]:
                locator.select_option(index=1, timeout=5000)
        elif champ["type"] in ("checkbox", "radio"):
            if champ["requis"]:
                locator.check(timeout=5000)
        elif champ["vide"]:
            locator.fill(valeurs.get(champ["type"], "Essai forge-tests"), timeout=5000)


def jouer_double_soumission(page, base: str, ecran: str, formulaire: dict, controles) -> dict:  # noqa: ANN001
    cas = _cas("d2", ecran, formulaire["sel"],
               f"formulaire envoyé par « {formulaire['libelle']} » ({formulaire['bouton']})")
    obstacle = controles.ouvrir_ecran(page, base, ecran)
    if obstacle is not None:
        return {**cas, "motif": obstacle}
    ecritures: list[str] = []

    def compter(requete) -> None:  # noqa: ANN001
        if requete.method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
            ecritures.append(f"{requete.method} {urlparse(requete.url).path}")

    page.on("request", compter)
    try:
        _remplir(page, formulaire, None)
        page.evaluate(_JS_COMPTEUR_ENVOIS, formulaire["sel"])
        page.locator(formulaire["bouton"]).first.dblclick(timeout=5000)
        page.wait_for_timeout(FENETRE_ENVOIS_MS)
    except Exception as erreur:  # noqa: BLE001
        return {**cas, "motif": f"double clic injouable ({type(erreur).__name__})"}
    finally:
        page.remove_listener("request", compter)
    if not ecritures:
        return {**cas, "motif": (
            "le double clic n a émis aucune requête d écriture (champ requis non rempli, envoi en "
            "GET ?) — rien à compter"
        ), "non_jugeable": True}
    if len(ecritures) >= 2:
        return {**cas, "joue": True, "defaut": (
            f"double soumission acceptée : un double clic sur « {formulaire['libelle']} » émet "
            f"{len(ecritures)} écritures ({', '.join(ecritures[:4])}) — le bouton n est ni "
            "désactivé ni gardé après le premier envoi"
        )}
    return {**cas, "joue": True, "motif": f"une seule écriture ({ecritures[0]})"}


def jouer_aller_retour(page, base: str, ecran: str, formulaire: dict, controles) -> dict:  # noqa: ANN001
    cas = _cas("e", ecran, formulaire["sel"],
               f"formulaire envoyé par « {formulaire['libelle']} » ({formulaire['bouton']})")
    if not formulaire.get("texte"):
        return {**cas, "motif": "aucun champ de texte où écrire une valeur reconnaissable",
                "non_jugeable": True}
    obstacle = controles.ouvrir_ecran(page, base, ecran)
    if obstacle is not None:
        return {**cas, "motif": obstacle}
    marqueur = f"forge-tests {uuid.uuid4().hex[:8]}"
    navigation_post: list[str] = []

    def suivre(requete) -> None:  # noqa: ANN001
        if requete.is_navigation_request() and requete.method.upper() != "GET":
            navigation_post.append(requete.url)

    page.on("request", suivre)
    try:
        _remplir(page, formulaire, marqueur)
        page.locator(formulaire["bouton"]).first.click(timeout=5000)
        _attendre(page)
        vu_apres_envoi = marqueur in (page.inner_text("body") or "")
        # Recharger par une navigation GET : recharger une réponse à un POST le RÉÉMETTRAIT.
        retour = base + ecran if navigation_post else page.url
        page.goto(retour, wait_until="networkidle", timeout=45000)
        page.wait_for_timeout(ATTENTE_MS)
        vu_apres_rechargement = marqueur in (page.inner_text("body") or "")
    except Exception as erreur:  # noqa: BLE001
        return {**cas, "motif": f"aller-retour injouable ({type(erreur).__name__})"}
    finally:
        page.remove_listener("request", suivre)
    cas["ecrit"] = marqueur
    if not vu_apres_envoi:
        return {**cas, "motif": (
            f"la valeur « {marqueur} » ne s affiche pas sur l écran après l envoi — l aller-retour "
            "n est pas constatable ici"
        ), "non_jugeable": True}
    if not vu_apres_rechargement:
        return {**cas, "joue": True, "defaut": (
            f"donnée perdue au rechargement : « {marqueur} », affichée après l envoi de "
            f"« {formulaire['libelle']} », a disparu une fois l écran rechargé — elle n a été "
            "gardée qu en mémoire"
        )}
    return {**cas, "joue": True, "motif": f"« {marqueur} » relue après rechargement"}


def jouer_chargement(page, base: str, ecran: str, controles) -> dict | None:  # noqa: ANN001
    """None quand l écran ne charge aucune donnée par requête (rien à juger)."""
    cas = _cas("h3", ecran, "chargement", f"chargement des données de l écran {ecran}")
    retenues: list = []
    donnees: list[str] = []
    lacher = [False]

    def retenir(route) -> None:  # noqa: ANN001
        if route.request.resource_type in ("xhr", "fetch") and not lacher[0]:
            donnees.append(urlparse(route.request.url).path)
            retenues.append(route)
            return
        route.continue_()

    page.route("**/*", retenir)
    try:
        page.goto(base + ecran, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(RETENUE_CHARGEMENT_MS)
        pendant = page.evaluate(_JS_CHARGEMENT) if retenues else None
    except Exception as erreur:  # noqa: BLE001
        pendant, cas["motif"] = None, f"chargement injouable ({type(erreur).__name__})"
    finally:
        lacher[0] = True
        for route in retenues:
            with contextlib.suppress(Exception):
                route.continue_()
        with contextlib.suppress(Exception):
            page.unroute("**/*", retenir)
    if pendant is None:
        return cas if cas["motif"] else None
    try:
        _attendre(page)
        apres = page.evaluate(_JS_CHARGEMENT)
    except Exception as erreur:  # noqa: BLE001
        return {**cas, "motif": f"fin de chargement illisible ({type(erreur).__name__})"}
    requetes = ", ".join(dict.fromkeys(donnees))
    if not pendant["indicateurs"]:
        vide = (
            f" et l écran affiche « {pendant['vide']} », comme si les données étaient vides"
            if pendant["vide"] else ""
        )
        return {**cas, "joue": True, "defaut": (
            f"chargement sans état intermédiaire : pendant {RETENUE_CHARGEMENT_MS} ms de "
            f"chargement ({requetes}), aucun indicateur (aria-busy, progressbar, « Chargement »)"
            f"{vide}"
        )}
    if apres["indicateurs"]:
        return {**cas, "joue": True, "defaut": (
            f"indicateur de chargement qui ne s éteint pas : « {apres['indicateurs'][0]} » reste "
            f"affiché une fois les données reçues ({requetes})"
        )}
    return {**cas, "joue": True, "motif": f"indicateur « {pendant['indicateurs'][0]} » pendant "
            f"le chargement ({requetes}), éteint ensuite"}


def _etat_vu(page) -> list:  # noqa: ANN001
    return [page.evaluate(_JS_ETAT_VU), page.evaluate(_JS_LIGNES)]


def jouer_lien_profond(
    page, contexte, base: str, ecran: str, candidats: list[dict], controles  # noqa: ANN001
) -> dict | None:
    """None quand aucun contrôle de l écran n écrit son état dans l adresse."""
    for candidat in candidats[:PLAFOND_CANDIDATS_ADRESSE]:
        cas = _cas("h4", ecran, candidat["sel"],
                   f"contrôle « {candidat['libelle']} » ({candidat['sel']})")
        if controles.ouvrir_ecran(page, base, ecran) is not None:
            return None
        try:
            initial, adresse_initiale = _etat_vu(page), page.url
            locator = page.locator(candidat["sel"]).first
            if candidat["type"] == "liste":
                courant = locator.evaluate("(s) => s.selectedIndex")
                locator.select_option(index=1 if courant == 0 else 0, timeout=5000)
            else:
                locator.click(timeout=5000)
            _attendre(page)
            adresse = page.url
        except Exception:  # noqa: BLE001 — un candidat injouable n est pas la surface cherchée
            continue
        avant, apres = urlparse(adresse_initiale), urlparse(adresse)
        inchangee = (apres.query, apres.fragment) == (avant.query, avant.fragment)
        if apres.path != avant.path or inchangee:
            continue
        etat = _etat_vu(page)
        if etat == initial:
            continue
        nouvelle = contexte.new_page()
        try:
            nouvelle.goto(adresse, wait_until="networkidle", timeout=45000)
            nouvelle.wait_for_timeout(ATTENTE_MS)
            relu = _etat_vu(nouvelle)
        except Exception as erreur:  # noqa: BLE001
            return {**cas, "motif": f"lien profond injouable ({type(erreur).__name__})"}
        finally:
            with contextlib.suppress(Exception):
                nouvelle.close()
        porte = adresse.removeprefix(base)
        if relu != etat:
            return {**cas, "joue": True, "defaut": (
                f"état d adresse non relu : « {candidat['libelle']} » écrit l état dans "
                f"l adresse ({porte}), mais ouvrir cette adresse montre un autre état — "
                f"attendu {_resume_etat(etat)}, relu {_resume_etat(relu)}"
            )}
        return {**cas, "joue": True, "motif": f"l adresse {porte} rouvre le même état"}
    return None


def _resume_etat(etat: list) -> str:
    indices, lignes = etat
    morceaux = [f"« {i[:40]} »" for i in indices[:3]]
    if lignes:
        morceaux.append(f"{len(lignes)} ligne(s), première « {lignes[0][:40]} »")
    return " ; ".join(morceaux) or "aucun indice d état"


def jouer_formats(page, base: str, ecran: str, surface: dict, controles) -> list[dict]:  # noqa: ANN001
    resultats: list[dict] = []
    obstacle = controles.ouvrir_ecran(page, base, ecran)
    if obstacle is not None:
        return [{**_cas("i3", ecran, "formats", f"formats de l écran {ecran}"), "motif": obstacle}]
    langue = surface["langue"]
    try:
        texte = page.inner_text("body") or ""
    except Exception:  # noqa: BLE001
        texte = ""
    if langue and _formats_lisibles(texte):
        fautes = fautes_de_format(texte, langue)
        cas = _cas("i3", ecran, f"formats:{langue}", f"montants et dates de l écran ({langue})")
        resultats.append({**cas, "joue": True, "defaut": (
            f"format contraire à la langue « {langue} » du document : "
            + " · ".join(f"« {f} »" for f in fautes[:5])
        ) if fautes else None})
    for bascule in surface["bascules"][:1]:
        cas = _cas("i3", ecran, f"bascule:{bascule['code']}",
                   f"sélecteur de langue « {bascule['libelle']} » ({bascule['sel']})")
        try:
            locator = page.locator(bascule["sel"]).first
            if bascule["type"] == "liste":
                locator.select_option(index=bascule["index"], timeout=5000)
            else:
                locator.click(timeout=5000)
            _attendre(page)
            nouvelle = (page.evaluate(
                "() => (document.documentElement.getAttribute('lang') || '').toLowerCase()"
            ) or "")[:2]
            apres = page.inner_text("body") or ""
        except Exception as erreur:  # noqa: BLE001
            resultats.append({**cas, "motif": f"changement de langue injouable "
                              f"({type(erreur).__name__})"})
            continue
        if nouvelle != bascule["code"]:
            resultats.append({**cas, "joue": True, "defaut": (
                f"changement de langue incomplet : « {bascule['libelle']} » devait passer en "
                f"« {bascule['code']} », le document reste en « {nouvelle or 'sans lang'} »"
                + (" et son texte n a pas changé" if apres == texte else "")
            )})
            continue
        fautes = fautes_de_format(apres, nouvelle)
        resultats.append({**cas, "joue": True, "defaut": (
            f"formats restés dans l ancienne langue après le passage en « {nouvelle} » : "
            + " · ".join(f"« {f} »" for f in fautes[:5])
        ) if fautes else None, "motif": "" if fautes else f"langue « {nouvelle} », formats tenus"})
    return resultats


def _actions_interdites(matrice: dict) -> dict[str, list[dict]]:
    """Par rôle, les actions que la matrice des droits lui refuse (401, 403 ou 404)."""
    from forge_tests import droits

    par_role: dict[str, list[dict]] = {}
    for cellule in droits.cellules(matrice):
        code = cellule["code"]
        if isinstance(code, int) and code in (401, 403, 404) and cellule["route"]:
            par_role.setdefault(cellule["profil"], []).append(cellule)
    return par_role


def jouer_droits(page, base: str, ecran: str, role: str, interdites: list[dict], ecrire: bool,
                 controles) -> list[dict]:  # noqa: ANN001
    """Les contrôles d actions interdites à ce rôle, vus sur cet écran, et actionnés si permis."""
    if controles.ouvrir_ecran(page, base, ecran) is not None:
        return []
    try:
        vus = page.evaluate(_JS_ACTIONS) or []
    except Exception:  # noqa: BLE001
        return []
    resultats: list[dict] = []
    for action in interdites:
        motif = _motif_route(action["route"])
        nom = _norme_libelle(action["action"])
        for controle in vus:
            chemin = urlparse(controle["adresse"]).path if controle["adresse"] else ""
            par_cible = controle["methode"] == action["methode"] and bool(motif.match(chemin))
            par_libelle = bool(nom) and nom in _norme_libelle(controle["libelle"])
            if not (par_cible or par_libelle):
                continue
            cas = _cas("g", ecran, f"{role}|{action['action']}",
                       f"action « {action['action']} » interdite au rôle « {role} » "
                       f"({action['methode']} {action['route']}, attendu {action['code']})")
            vu = (f"le contrôle « {controle['libelle']} » ({controle['sel']}) est montré au rôle "
                  f"« {role} » sur l écran {ecran}")
            if not ecrire:
                resultats.append({**cas, "joue": True, "severite": "signale",
                                  "classe": classes.ACTION_INTERDITE_MONTREE, "defaut": (
                    f"{vu} ; non actionné ({VARIABLE_ECRITURE} absente)")})
                break
            reponses: list[tuple[str, int]] = []

            def noter(reponse, action=action, reponses=reponses) -> None:  # noqa: ANN001
                requete = reponse.request
                if requete.method.upper() == action["methode"] and _motif_route(
                    action["route"]
                ).match(urlparse(reponse.url).path):
                    reponses.append((urlparse(reponse.url).path, reponse.status))

            page.on("response", noter)
            try:
                page.locator(controle["sel"]).first.click(timeout=5000)
                _attendre(page)
            except Exception as erreur:  # noqa: BLE001
                resultats.append({**cas, "motif": f"{vu} ; clic injouable "
                                  f"({type(erreur).__name__})"})
                break
            finally:
                page.remove_listener("response", noter)
            acceptees = [r for r in reponses if r[1] < 400]
            if acceptees:
                resultats.append({**cas, "joue": True, "defaut": (
                    f"action interdite accomplie : {vu}, et son clic aboutit "
                    f"({action['methode']} {acceptees[0][0]} → {acceptees[0][1]}, la matrice "
                    f"attend {action['code']})")})
            else:
                refus = f" ({reponses[0][1]})" if reponses else " (aucune requête de l action)"
                resultats.append({**cas, "joue": True, "severite": "signale",
                                  "classe": classes.ACTION_INTERDITE_MONTREE, "defaut": (
                    f"{vu} ; son clic est refusé{refus} — un contrôle voué au refus ne se montre "
                    "pas")})
            break
    return resultats


# --- Lecture des parcours du produit -------------------------------------------------------------


def lire_parcours(navigateur, parcours: list[trace_parcours.Parcours]) -> dict:  # noqa: ANN001
    """Par famille, le nombre de gestes du parcours du produit qui visent sa surface."""
    bilan = {"gestes": 0, "lus": 0, "au_dela_du_plafond": 0, "par_famille": {}}
    contexte = navigateur.new_context()
    contexte.route("**/*", lambda route: route.abort())
    page = contexte.new_page()
    try:
        for unite in parcours:
            for geste in unite.gestes:
                bilan["gestes"] += 1
                if bilan["lus"] >= PLAFOND_GESTES:
                    bilan["au_dela_du_plafond"] += 1
                    continue
                document = geste.document()
                if document is None or not geste.principal:
                    continue
                bilan["lus"] += 1
                try:
                    page.set_content(document, wait_until="domcontentloaded", timeout=15000)
                    familles = page.evaluate(_JS_FAMILLES_DU_GESTE) or []
                except Exception:  # noqa: BLE001 — un instantané illisible se compte, il n accuse pas
                    continue
                for famille in familles:
                    if famille == "formulaire":
                        cles = ["e", *(["d2"] if geste.geste == "dblclick" else [])]
                    else:
                        cles = [famille]
                    for cle in cles:
                        bilan["par_famille"][cle] = bilan["par_famille"].get(cle, 0) + 1
    finally:
        with contextlib.suppress(Exception):
            contexte.close()
    return bilan


def _lecture_parcours(famille: str, bilan: dict | None, provenance: str) -> dict:
    if bilan is None:
        return {"gestes": 0, "lecture": "aucun parcours du produit lisible"}
    if famille in ("g", "h3"):
        return {"gestes": 0, "lecture": (
            "non lisible dans une trace : "
            + ("la session et le rôle d une étape" if famille == "g" else "l attente d un état")
        )}
    n = bilan["par_famille"].get(famille, 0)
    precision = " (le rechargement ne se lit pas dans la trace)" if famille == "e" else ""
    if famille == "d2":
        precision = " (double clic sur un envoi)"
    return {"gestes": n, "lecture": (
        f"{n} geste(s) du parcours du produit visent cette surface{precision} — {provenance}"
        if n else f"aucun geste du parcours du produit ne vise cette surface — {provenance}"
    )}


# --- Analyse -------------------------------------------------------------------------------------


def _skip(
    cible: Path, notes: list[str], motif: str, familles: dict | None = None
) -> SortieAdaptateur:
    sortie = SortieAdaptateur(NOM, PAN, str(cible), "SKIP", non_juge=[*NON_JUGE, *notes, motif])
    if familles is not None:
        sortie.surface = {"familles": familles}
    return sortie


def analyser(cible: Path) -> SortieAdaptateur:
    from forge_tests import droits
    from forge_tests.adaptateurs import controles, qualif
    from forge_tests.qualification import declarer

    config = qualif._config(cible)
    base = config["base"]
    if not base:
        declarer(cible, "acces", CHAMPS_REQUIS_INSTANCE)
        return _skip(cible, [], (
            "gestes : aucune instance servie déclarée — les huit familles se jouent sur les écrans "
            "SERVIS ; fournir FORGE_TESTS_QUALIF_URL (à défaut FORGE_TESTS_BASE_URL) puis "
            "`--reprendre` le rapport"
        ))
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return _skip(cible, [], (
            "gestes : Playwright absent de l environnement de Forge Tests — `uv sync` puis "
            "`uv run playwright install chromium`"
        ))
    ecrire = ecriture_declaree()
    parcours, provenance, notes = parcours_disponibles(cible)
    departs = ["/", *config["amorces"]]
    for unite in parcours:
        for url in unite.ecrans:
            chemin = _chemin_de_parcours(url)
            if chemin is not None:
                departs.append(chemin)
    departs = list(dict.fromkeys(departs))
    matrice = droits.lire(cible)
    interdites = _actions_interdites(matrice) if matrice and "_illisible" not in matrice else {}
    cas: list[dict] = []
    bilan_parcours = None
    motifs_famille: dict[str, str] = {}
    try:
        with sync_playwright() as pw:
            navigateur = pw.chromium.launch()
            if parcours:
                bilan_parcours = lire_parcours(navigateur, parcours)
            pages, notes_sessions = controles._contextes(navigateur, config)
            notes.extend(n.replace("controles : ", "gestes : ") for n in notes_sessions)
            _role0, page, contexte = pages[0]
            ecrans, notes_visite = _visiter(page, base, departs, _plafond(), controles)
            notes.extend(notes_visite)
            for ecran, surface in ecrans.items():
                for entete in surface["a3"][:3]:
                    cas.append(jouer_tri(page, base, ecran, entete, controles))
                for suivant in surface["a4"][:1]:
                    cas.append(jouer_pagination(page, base, ecran, suivant, controles))
                if surface["h4"]:
                    trouve = jouer_lien_profond(page, contexte, base, ecran, surface["h4"],
                                                controles)
                    if trouve is not None:
                        cas.append(trouve)
                if surface["i3"]["bascules"] or (
                    surface["i3"]["langue"] and _formats_lisibles(surface["texte"])
                ):
                    cas.extend(jouer_formats(page, base, ecran, surface["i3"], controles))
                if surface["requetes_de_donnees"]:
                    chargement = jouer_chargement(page, base, ecran, controles)
                    if chargement is not None:
                        cas.append(chargement)
                for formulaire in surface["formulaires"][:2]:
                    if not ecrire:
                        motifs_famille.setdefault("d2", (
                            f"formulaire d écriture trouvé ({ecran}, « {formulaire['libelle']} »), "
                            f"non joué : l instance n est pas déclarée modifiable "
                            f"({VARIABLE_ECRITURE}=1)"))
                        motifs_famille.setdefault("e", motifs_famille["d2"])
                        continue
                    cas.append(jouer_double_soumission(page, base, ecran, formulaire, controles))
                    cas.append(jouer_aller_retour(page, base, ecran, formulaire, controles))
            roles = [role for role, _p, _c in pages if role]
            if interdites and len(roles) >= 2:
                for role, page_role, _c in pages:
                    if not interdites.get(role):
                        continue
                    for ecran in ecrans:
                        cas.extend(jouer_droits(page_role, base, ecran, role,
                                                interdites.get(role, []), ecrire, controles))
                for role in roles:
                    for action in interdites.get(role, []):
                        cle = f"{role}|{action['action']}"
                        if not any(c["famille"] == "g" and c["cle"] == cle for c in cas):
                            libelle = f"action « {action['action']} » interdite au rôle « {role} »"
                            cas.append({**_cas("g", "*", cle, libelle), "joue": True, "motif": (
                                "aucun contrôle de l action montré à ce rôle sur les "
                                f"{len(ecrans)} écran(s) visité(s)")})
            elif not matrice:
                motifs_famille["g"] = (
                    "aucune matrice des droits (forge/matrice-droits.json) : aucune action n est "
                    "déclarée interdite à un rôle"
                )
            elif "_illisible" in matrice:
                motifs_famille["g"] = f"matrice des droits illisible — {matrice['_illisible']}"
            elif not interdites:
                motifs_famille["g"] = "la matrice des droits n interdit aucune action à un rôle"
            else:
                motifs_famille["g"] = (
                    f"{len(roles)} session(s) étiquetée(s) par rôle : il en faut une par rôle, et "
                    "au moins deux (FORGE_TESTS_QUALIF_STORAGE_STATES)"
                )
            for _role, _page, contexte_role in pages:
                with contextlib.suppress(Exception):
                    contexte_role.close()
            navigateur.close()
    except Exception as erreur:  # noqa: BLE001 — un pan qui ne peut pas voir le DÉCLARE
        return _skip(cible, notes, f"gestes : instance {base} non parcourable "
                     f"({type(erreur).__name__})")
    return conclure(cible, base, ecrans, cas, motifs_famille, bilan_parcours, provenance, notes,
                    ecrire)


def conclure(
    cible: Path,
    base: str,
    ecrans: dict,
    cas: list[dict],
    motifs_famille: dict[str, str],
    bilan_parcours: dict | None,
    provenance: str,
    notes: list[str],
    ecrire: bool,
) -> SortieAdaptateur:
    """Chaque geste joué est un élément ; chaque défaut, un constat de la classe de sa famille ;
    chaque famille, une lecture déclarée au rapport."""
    elements: list[Element] = []
    exerces: set[str] = set()
    constats: list[Finding] = []
    messages: dict[str, str] = {}
    familles: dict[str, dict] = {}
    for code, famille in FAMILLES.items():
        siens = [c for c in cas if c["famille"] == code]
        joues = [c for c in siens if c["joue"]]
        tentes = [c for c in siens if not c["joue"] and not c.get("non_jugeable")]
        for c in joues + tentes:
            identifiant = f"geste:{code}:{c['ecran']}|{c['cle']}"
            localisation = f"{base}{c['ecran']}" if c["ecran"].startswith("/") else base
            elements.append(Element(identifiant, PAN, f"{famille['titre']} — {c['libelle']}",
                                    localisation, provenance="produit"))
            if c["joue"]:
                exerces.add(identifiant)
            else:
                messages[identifiant] = (
                    f"{famille['titre']} — {c['libelle']} sur l écran {c['ecran']} : surface "
                    f"trouvée, geste injouable — {c['motif']}"
                )
            if c["defaut"]:
                constats.append(Finding(
                    id=identifiant, classe=c["classe"] or famille["classe"],
                    localisation=localisation, message=f"{c['defaut']} (écran {c['ecran']})",
                    severite=c["severite"], risque=coter(PAN, identifiant, localisation),
                ))
        non_jugeables = [c for c in siens if c.get("non_jugeable")]
        defauts = [c for c in joues if c["defaut"] and c["severite"] == "bloquant"]
        if joues or tentes:
            # Une surface trouvée dont le geste est injouable n est pas « non exercée faute de
            # surface » : c est un constat, et la famille ne passe pas.
            statut = "exercee" if joues else "non_exercee"
            verdict = "FAIL" if defauts or tentes else "PASS"
            motif = (
                f"{len(joues)} geste(s) joué(s) sur {len({c['ecran'] for c in joues})} écran(s), "
                f"{len(defauts)} défaut(s)"
                + (f", {len(tentes)} geste(s) injouable(s) sur une surface trouvée" if tentes
                   else "")
            )
        else:
            statut, verdict = "non_exercee", "SKIP"
            if code in motifs_famille:
                motif = motifs_famille[code]
            elif non_jugeables:
                motif = "surface trouvée mais non jugeable — " + " ; ".join(
                    f"{c['ecran']} : {c['motif']}" for c in non_jugeables[:3]
                )
            else:
                motif = (
                    f"surface introuvable sur les {len(ecrans)} écran(s) visité(s) "
                    f"({', '.join(list(ecrans)[:6])}{' …' if len(ecrans) > 6 else ''})"
                )
        familles[code] = {
            "ticket": famille["ticket"], "titre": famille["titre"], "ecriture": famille["ecriture"],
            "statut": statut, "verdict": verdict, "motif": motif,
            "ecrans": sorted({c["ecran"] for c in joues}),
            "cas": [{k: c[k] for k in ("ecran", "cle", "libelle", "joue", "motif", "defaut")}
                    | ({"ecrit": c["ecrit"]} if c.get("ecrit") else {}) for c in siens],
            "parcours_du_produit": _lecture_parcours(code, bilan_parcours, provenance),
        }
    lectures = [
        f"gestes : famille {code} ({f['titre']}, {f['ticket']}) — "
        + ("EXERCÉE" if f["statut"] == "exercee" else "NON EXERCÉE") + f" : {f['motif']}"
        for code, f in familles.items()
    ]
    ecrits = [c["ecrit"] for c in cas if c.get("ecrit")]
    if ecrits:
        notes.append(
            f"gestes : {len(ecrits)} valeur(s) écrite(s) sur l instance par l aller-retour, à "
            f"retirer : {', '.join(ecrits)}"
        )
    notes.append(
        f"gestes : écritures {'DÉCLARÉES' if ecrire else 'NON déclarées'} ({VARIABLE_ECRITURE}) ; "
        f"{len(ecrans)} écran(s) visité(s) sur {base}"
    )
    if bilan_parcours is not None:
        notes.append(
            f"gestes : parcours du produit lus — {provenance} ; "
            f"{bilan_parcours['gestes']} geste(s), {bilan_parcours['lus']} classé(s) par famille"
            + (f", {bilan_parcours['au_dela_du_plafond']} au-delà du plafond"
               if bilan_parcours["au_dela_du_plafond"] else "")
        )
    if not elements:
        return _skip(cible, [*notes, *lectures], (
            "gestes : aucune des huit familles n a trouvé sa surface sur les écrans visités — rien "
            "n est joué, et ce pan ne rend jamais vert sans geste joué"
        ), familles)
    sortie = evaluer_surface(NOM, PAN, str(cible), elements, exerces, SEUIL,
                             [*NON_JUGE, *notes, *lectures])
    for finding in sortie.findings:
        if finding.id in messages:
            finding.message = messages[finding.id]
    sortie.findings.extend(constats)
    if any(f.severite == "bloquant" for f in sortie.findings):
        sortie.verdict = "FAIL"
    if sortie.surface is not None:
        sortie.surface.update({
            "instance": base, "ecrans": sorted(ecrans), "ecriture_declaree": ecrire,
            "familles": familles,
        })
    return sortie

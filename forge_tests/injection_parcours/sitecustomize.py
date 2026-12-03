"""Injection de trace pour un parcours Playwright joue en Python — TF-3028.

Ce fichier n est PAS importe par forge-tests : le lanceur (`forge_tests.parcours_python`) pose son
dossier en tete de `PYTHONPATH` du processus de parcours, et l interpreteur le charge de lui-meme
au demarrage sous le nom `sitecustomize`. Le script du produit n est ni lu ni modifie.

Ce qu il fait : des que le script importe `playwright.sync_api`, chaque contexte qu il ouvre
(`Browser.new_context`, `Browser.new_page`, `BrowserType.launch_persistent_context`) demarre
`context.tracing` avec instantanes, et l archive est ecrite dans le dossier que designe
`FORGE_TESTS_TRACE_DOSSIER` quand le contexte se ferme, quand le navigateur se ferme, ou quand le
bloc `with sync_playwright()` se termine (y compris sur une exception : les gestes joues avant
l echec sont conserves). Un script qui pilote lui-meme `context.tracing.start/stop` n est pas
gene : son `start` devient sans effet tant que la trace de la forge court, et son `stop(path=...)`
ecrit son archive ET la notre.

Rien ici ne doit jamais faire echouer le script du produit : toute erreur de l injection est
ecrite dans `injection.log` du dossier de traces, que le lanceur lit et rapporte.
"""

from __future__ import annotations

import importlib.abc
import os
import shutil
import sys

_DOSSIER = os.environ.get("FORGE_TESTS_TRACE_DOSSIER") or ""

#: Les contextes dont la forge tient la trace : [{contexte, tracing, chemin, arrete}].
_ACTIFS: list[dict] = []
_ORIGINAUX: dict[str, object] = {}


def _noter(message: str) -> None:
    try:
        with open(os.path.join(_DOSSIER, "injection.log"), "a", encoding="utf-8") as journal:
            journal.write(message.replace("\n", " ") + "\n")
    except OSError:
        pass


def _entree(tracing: object) -> dict | None:
    for entree in _ACTIFS:
        if entree["tracing"] is tracing and not entree["arrete"]:
            return entree
    return None


def _demarrer(contexte: object) -> None:
    try:
        if contexte is None or any(e["contexte"] is contexte for e in _ACTIFS):
            return
        tracing = contexte.tracing  # type: ignore[attr-defined]
        chemin = os.path.join(_DOSSIER, f"{os.getpid()}-{len(_ACTIFS):04d}-trace.zip")
        _ORIGINAUX["start"](tracing, snapshots=True, screenshots=False, sources=False)  # type: ignore[operator]
        _ACTIFS.append(
            {"contexte": contexte, "tracing": tracing, "chemin": chemin, "arrete": False}
        )
    except Exception as erreur:  # noqa: BLE001 — l injection ne casse jamais le parcours
        _noter(f"demarrage de la trace impossible : {type(erreur).__name__}: {erreur}")


def _arreter(entree: dict) -> None:
    entree["arrete"] = True
    try:
        _ORIGINAUX["stop"](entree["tracing"], path=entree["chemin"])  # type: ignore[operator]
    except Exception as erreur:  # noqa: BLE001
        _noter(f"arret de la trace impossible : {type(erreur).__name__}: {erreur}")


def _tout_arreter(navigateur: object = None) -> None:
    for entree in list(_ACTIFS):
        if entree["arrete"]:
            continue
        if navigateur is not None:
            try:
                if entree["contexte"].browser is not navigateur:
                    continue
            except Exception:  # noqa: BLE001
                continue
        _arreter(entree)


def _brancher() -> None:
    """Enveloppe les points d entree de l API synchrone, une fois `playwright.sync_api` charge."""
    if _ORIGINAUX:
        return
    from playwright.sync_api import _context_manager, _generated

    navigateur, contexte = _generated.Browser, _generated.BrowserContext
    tracing, type_navigateur = _generated.Tracing, _generated.BrowserType
    _ORIGINAUX.update(
        start=tracing.start, stop=tracing.stop, close_contexte=contexte.close,
        close_navigateur=navigateur.close, new_context=navigateur.new_context,
        new_page=navigateur.new_page, persistant=type_navigateur.launch_persistent_context,
        sortie=_context_manager.PlaywrightContextManager.__exit__,
    )

    def new_context(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        resultat = _ORIGINAUX["new_context"](self, *args, **kwargs)  # type: ignore[operator]
        _demarrer(resultat)
        return resultat

    def new_page(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        page = _ORIGINAUX["new_page"](self, *args, **kwargs)  # type: ignore[operator]
        _demarrer(getattr(page, "context", None))
        return page

    def persistant(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        resultat = _ORIGINAUX["persistant"](self, *args, **kwargs)  # type: ignore[operator]
        _demarrer(resultat)
        return resultat

    def close_contexte(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        for entree in list(_ACTIFS):
            if entree["contexte"] is self and not entree["arrete"]:
                _arreter(entree)
        return _ORIGINAUX["close_contexte"](self, *args, **kwargs)  # type: ignore[operator]

    def close_navigateur(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        _tout_arreter(self)
        return _ORIGINAUX["close_navigateur"](self, *args, **kwargs)  # type: ignore[operator]

    def sortie(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        _tout_arreter()
        return _ORIGINAUX["sortie"](self, *args, **kwargs)  # type: ignore[operator]

    def start(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        if _entree(self) is not None:
            return None  # la trace de la forge court deja : le start du produit est sans effet
        return _ORIGINAUX["start"](self, *args, **kwargs)  # type: ignore[operator]

    def stop(self, *args, path=None, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        entree = _entree(self)
        if entree is None:
            return _ORIGINAUX["stop"](self, *args, path=path, **kwargs)  # type: ignore[operator]
        _arreter(entree)
        if path:  # le produit a demande son propre fichier : il l a aussi
            try:
                shutil.copyfile(entree["chemin"], path)
            except OSError as erreur:
                _noter(f"copie de la trace du produit impossible : {type(erreur).__name__}")
        return None

    navigateur.new_context, navigateur.new_page = new_context, new_page
    navigateur.close = close_navigateur
    type_navigateur.launch_persistent_context = persistant
    contexte.close = close_contexte
    tracing.start, tracing.stop = start, stop
    _context_manager.PlaywrightContextManager.__exit__ = sortie


class _Chercheur(importlib.abc.MetaPathFinder):
    """Branche l injection juste apres le chargement de `playwright.sync_api`, sans l importer
    avant le script : un interpreteur sans Playwright reste intact."""

    def find_spec(self, nom, chemin=None, cible=None):  # noqa: ANN001, ANN201
        if nom != "playwright.sync_api":
            return None
        for chercheur in sys.meta_path:
            if chercheur is self:
                continue
            try:
                spec = chercheur.find_spec(nom, chemin, cible)  # type: ignore[call-arg]
            except Exception:  # noqa: BLE001
                continue
            if spec is None or spec.loader is None:
                continue
            charger = spec.loader.exec_module

            def exec_module(module, _charger=charger):  # noqa: ANN001, ANN202
                _charger(module)
                try:
                    _brancher()
                except Exception as erreur:  # noqa: BLE001
                    _noter(f"branchement impossible : {type(erreur).__name__}: {erreur}")

            spec.loader.exec_module = exec_module  # type: ignore[method-assign]
            return spec
        return None


if _DOSSIER and os.path.isdir(_DOSSIER):
    sys.meta_path.insert(0, _Chercheur())

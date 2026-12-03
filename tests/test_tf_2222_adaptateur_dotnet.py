"""TF-2222 (reste) — l'adaptateur `dotnet test`.

La décision du 06/11/2026 : « forge-tests reconnaît le front par son package.json et le back par ses
manifestes (*.csproj), joue dotnet test, et n'émet pas de constat « destination absente » quand
l'inventaire des routes est vide. » La reconnaissance est livrée depuis f924b20 ; le pan `dotnet`
joue `dotnet test`. Ce fichier tient ses sens :

  - DÉTECTION : `*.csproj`, `*.sln`, `*.slnx`, projet de test reconnu à son manifeste ;
  - `dotnet` ABSENT du poste (`dotnet --version`) : SKIP motivé, jamais PASS ;
  - LECTURE DU RÉSULTAT : rapport TRX réel (un test rouge nommé ; un assemblage refusé par la
    stratégie de contrôle d'application du poste, mesuré le 03/12/2026), jamais le seul code de
    sortie ;
  - CAS EXÉCUTÉ RÉEL, seulement si `dotnet` est installé et peut exécuter un test sur ce poste :
    un projet vert rend PASS, le même rendu rouge rend FAIL et nomme le test.
"""

from __future__ import annotations

import os
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from forge_tests import classes, disposition, execution
from forge_tests.adaptateurs import PANS_ATTENDUS, REGISTRE, dotnet

CSPROJ_TEST = (
    '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
    "</PropertyGroup><ItemGroup>"
    '<PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.12.0" />'
    "</ItemGroup></Project>"
)
CSPROJ_API = '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup /></Project>'

# Rapport TRX réel (dotnet 10.0.404, xunit 2.9.3, relevé le 03/12/2026), abrégé : un test vert, un
# rouge, un ignoré dont la définition manque.
TRX_ROUGE = """\ufeff<?xml version="1.0" encoding="utf-8"?>
<TestRun id="bfc28541" name="essai"
         xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010">
  <Results>
    <UnitTestResult executionId="a" testId="62be" testName="UnTest.Addition" outcome="Passed" />
    <UnitTestResult executionId="b" testId="82eb" testName="UnTest.Rouge" outcome="Failed">
      <Output><ErrorInfo>
        <Message>Assert.Equal() Failure: Values differ&#xD;
Expected: 5&#xD;
Actual:   4</Message>
        <StackTrace>   at UnTest.Rouge() in C:\\p\\UnTest.cs:line 5</StackTrace>
      </ErrorInfo></Output>
    </UnitTestResult>
    <UnitTestResult executionId="c" testId="93fc" testName="UnTest.Ignore" outcome="NotExecuted" />
  </Results>
  <TestDefinitions>
    <UnitTest name="UnTest.Rouge" id="82eb">
      <TestMethod codeBase="C:\\art\\Tests.dll" className="UnTest" name="Rouge" />
    </UnitTest>
    <UnitTest name="UnTest.Addition" id="62be">
      <TestMethod codeBase="C:\\art\\Tests.dll" className="UnTest" name="Addition" />
    </UnitTest>
  </TestDefinitions>
  <ResultSummary outcome="Failed">
    <Counters total="3" executed="2" passed="1" failed="1" error="0" notExecuted="1" />
  </ResultSummary>
</TestRun>
"""
# Rapport TRX réel d'un assemblage que la stratégie de contrôle d'application du poste a refusé de
# charger : aucun résultat, zéro test, et c'est la seule trace qui dit pourquoi.
TRX_BLOQUE = """<?xml version="1.0" encoding="utf-8"?>
<TestRun id="1bb6fb4b" name="essai"
         xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010">
  <ResultSummary outcome="Failed">
    <Counters total="0" executed="0" passed="0" failed="0" error="0" />
    <RunInfos>
      <RunInfo computerName="PC" outcome="Error" timestamp="2026-12-03T13:47:53+01:00">
        <Text>[xUnit.net 00:00:00.64] Tests: Catastrophic failure: System.IO.FileLoadException:
Could not load file or assembly 'C:\\Temp\\Tests.dll'. Une stratégie de contrôle d’application a
bloqué ce fichier. (0x800711C7)</Text>
      </RunInfo>
      <RunInfo computerName="PC" outcome="Warning" timestamp="2026-12-03T13:47:53+01:00">
        <Text>Aucun test n'est disponible dans C:\\Temp\\Tests.dll.</Text>
      </RunInfo>
    </RunInfos>
  </ResultSummary>
</TestRun>
"""
TRX_VIDE = (
    '<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010">'
    '<ResultSummary><Counters total="0" executed="0" /></ResultSummary></TestRun>'
)


def _ecrire(racine: Path, relatif: str, texte: str) -> Path:
    chemin = racine / relatif
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(texte, encoding="utf-8")
    return chemin


@pytest.fixture(autouse=True)
def _memoire_propre():
    dotnet.oublier()
    yield
    dotnet.oublier()


def _verdict_motif(sortie) -> tuple[str, str]:
    return sortie.verdict, (sortie.non_juge[-1] if sortie.non_juge else "")


# --- Le pan est câblé -------------------------------------------------------------------------
def test_le_pan_dotnet_est_au_registre_et_attendu() -> None:
    assert REGISTRE["dotnet-test"] is dotnet
    assert "dotnet" in PANS_ATTENDUS
    assert dotnet.PAN == "dotnet" and dotnet.POUR_COUVRIR and dotnet.CHAPITRES


# --- Détection --------------------------------------------------------------------------------
def test_un_projet_sans_manifeste_dotnet_est_sans_objet_et_le_prouve(tmp_path: Path) -> None:
    _ecrire(tmp_path, "index.html", "<html></html>")
    sortie = dotnet.analyser(tmp_path)
    verdict, motif = _verdict_motif(sortie)
    assert verdict == "NA" and "aucun `*.csproj`, `*.sln` ni `*.slnx`" in motif
    assert dotnet.sans_objet(tmp_path) is not None


def test_un_csproj_ou_une_solution_ecarte_le_sans_objet(tmp_path: Path) -> None:
    _ecrire(tmp_path, "BACK/Api/Api.csproj", CSPROJ_API)
    assert dotnet.sans_objet(tmp_path) is None
    autre = tmp_path / "autre"
    _ecrire(autre, "Produit.slnx", "<Solution />")
    assert disposition.solutions_dotnet(autre) == [autre / "Produit.slnx"]
    assert dotnet.sans_objet(autre) is None


def test_le_projet_de_test_se_reconnait_a_son_manifeste(tmp_path: Path) -> None:
    _ecrire(tmp_path, "BACK/Api/Api.csproj", CSPROJ_API)
    _ecrire(tmp_path, "BACK/Api.Tests/Api.Tests.csproj", CSPROJ_TEST)
    _ecrire(tmp_path, "BACK/Mstest/Mstest.csproj", '<Project Sdk="MSTest.Sdk/3.6.4" />')
    _ecrire(
        tmp_path, "BACK/Drapeau/Drapeau.csproj",
        "<Project><PropertyGroup><IsTestProject>true</IsTestProject></PropertyGroup></Project>",
    )
    noms = [p.name for p in dotnet.projets_de_test(tmp_path)]
    assert noms == ["Api.Tests.csproj", "Drapeau.csproj", "Mstest.csproj"]


def test_une_solution_est_jouee_en_un_appel_et_prime_sur_ses_projets(tmp_path: Path) -> None:
    _ecrire(tmp_path, "BACK/Api.Tests/Api.Tests.csproj", CSPROJ_TEST)
    assert dotnet.cibles(tmp_path) == [tmp_path / "BACK/Api.Tests/Api.Tests.csproj"]
    _ecrire(tmp_path, "BACK/Produit.sln", "")
    _ecrire(tmp_path, "BACK/profond/Autre.sln", "")
    # la solution du niveau le moins profond ; une solution plus bas ne s'y ajoute pas
    assert dotnet.cibles(tmp_path) == [tmp_path / "BACK/Produit.sln"]


def test_un_back_sans_projet_de_test_est_un_skip_qui_le_dit_jamais_un_vert(tmp_path: Path) -> None:
    _ecrire(tmp_path, "BACK/Api/Api.csproj", CSPROJ_API)
    sortie = dotnet.analyser(tmp_path)
    verdict, motif = _verdict_motif(sortie)
    assert verdict == "SKIP"
    assert "aucun projet de test" in motif and "PAS couvert" in motif


# --- `dotnet` absent du poste -----------------------------------------------------------------
def test_dotnet_absent_du_path_rend_un_skip_motive(tmp_path: Path, monkeypatch) -> None:
    """Le cas du lot : `dotnet` introuvable. SKIP qui nomme le préalable et les cibles écartées."""
    _ecrire(tmp_path, "BACK/Api.Tests/Api.Tests.csproj", CSPROJ_TEST)
    monkeypatch.setattr(dotnet.shutil, "which", lambda _nom: None)
    sortie = dotnet.analyser(tmp_path)
    verdict, motif = _verdict_motif(sortie)
    assert verdict == "SKIP" and sortie.findings == [] and sortie.surface is None
    assert execution.PREALABLE_ABSENT in motif
    assert "`dotnet` est introuvable" in motif and "Api.Tests.csproj" in motif
    assert "ni un échec du produit ni un succès" in motif


def test_dotnet_absent_du_vrai_path_rend_aussi_un_skip(tmp_path: Path, monkeypatch) -> None:
    """Sans maquette de `which` : le PATH réel du processus est vidé."""
    _ecrire(tmp_path, "Api.Tests.csproj", CSPROJ_TEST)
    monkeypatch.setenv("PATH", str(tmp_path / "vide"))
    sortie = dotnet.analyser(tmp_path)
    assert sortie.verdict == "SKIP" and execution.PREALABLE_ABSENT in sortie.non_juge[-1]


def test_un_hote_dotnet_sans_sdk_est_un_dotnet_absent(tmp_path: Path, monkeypatch) -> None:
    """`dotnet` répond mais `dotnet --version` n'a pas de SDK : même verdict que l'absence."""
    _ecrire(tmp_path, "Api.Tests.csproj", CSPROJ_TEST)
    monkeypatch.setattr(dotnet.shutil, "which", lambda _nom: "dotnet-hote")
    monkeypatch.setattr(
        dotnet.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 145, "", "No .NET SDKs were found."),
    )
    sortie = dotnet.analyser(tmp_path)
    verdict, motif = _verdict_motif(sortie)
    assert verdict == "SKIP" and "code 145" in motif and "aucun SDK .NET" in motif


def test_la_sonde_lit_la_version_du_sdk(monkeypatch) -> None:
    monkeypatch.setattr(dotnet.shutil, "which", lambda _nom: "dotnet-x")
    monkeypatch.setattr(
        dotnet.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, "10.0.404\n", ""),
    )
    assert dotnet.sonde_dotnet() == ("dotnet-x", "10.0.404", "")
    assert dotnet._majeure("10.0.404") == 10 and dotnet._majeure("") == 0


# --- Lecture du rapport TRX -------------------------------------------------------------------
def test_le_trx_donne_un_essai_par_resultat_et_nomme_le_test_rouge() -> None:
    essais, compteurs, avis = dotnet.lire_trx(TRX_ROUGE.encode("utf-8"), "defaut")
    par_id = {e.id: e for e in essais}
    # l'assemblage de l'essai vient du `TestMethod` du rapport ; un résultat sans définition prend
    # le nom par défaut (celui de la cible)
    assert set(par_id) == {
        "Tests::UnTest.Addition", "Tests::UnTest.Rouge", "defaut::UnTest.Ignore"
    }
    assert par_id["Tests::UnTest.Addition"].verdict == "passant"
    rouge = par_id["Tests::UnTest.Rouge"]
    assert rouge.verdict == "non_passant" and "Values differ" in (rouge.pourquoi or "")
    assert par_id["defaut::UnTest.Ignore"].verdict == "non_execute"
    assert compteurs["executed"] == 2 and compteurs["failed"] == 1 and avis == []


def test_le_trx_d_un_assemblage_bloque_ne_porte_aucun_test_et_dit_pourquoi() -> None:
    essais, compteurs, avis = dotnet.lire_trx(TRX_BLOQUE.encode("utf-8"), "defaut")
    assert essais == [] and compteurs["total"] == 0
    assert len(avis) == 2 and "0x800711C7" in avis[0]
    obstacle = dotnet._obstacle("\n".join(avis))
    assert "stratégie de contrôle d application du poste (Smart App Control" in obstacle


def test_un_xml_illisible_leve_au_lieu_de_passer_pour_un_trx_vide() -> None:
    with pytest.raises(ET.ParseError):
        dotnet.lire_trx(b"<TestRun", "x")


@pytest.mark.parametrize(("trace", "attendu"), [
    ("Une stratégie de contrôle d’application a bloqué ce fichier. (0x800711C7)", "contrôle d"),
    ("An Application Control policy has blocked this file", "contrôle d"),
    ("error NU1301: Unable to load the service index for source https://api.nuget.org", "NuGet"),
    ("A compatible .NET SDK was not found. Requested 9.0.100 in global.json", "global.json"),
    ("error CS1002: ; attendu", ""),
])
def test_les_obstacles_d_environnement_se_lisent_dans_la_trace(trace: str, attendu: str) -> None:
    obstacle = dotnet._obstacle(trace)
    assert (attendu in obstacle) if attendu else obstacle == ""


# --- Le jeu : la chaîne entière, avec un `dotnet` simulé ---------------------------------------
def _simuler(monkeypatch, trx: str | None, code: int, sortie: str = "", version: str = "10.0.404"):
    """Remplace `dotnet` par un exécuteur qui écrit le TRX là où la commande le demande."""
    appels: list[list[str]] = []
    monkeypatch.setattr(dotnet.shutil, "which", lambda _nom: "dotnet-simule")
    monkeypatch.setattr(
        dotnet.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, version + "\n", ""),
    )

    def faux_run(commande, **_kwargs):
        appels.append(list(commande))
        if trx is not None:
            dossier = Path(commande[commande.index("--results-directory") + 1])
            dossier.mkdir(parents=True, exist_ok=True)
            (dossier / "resultat.trx").write_bytes(trx.encode("utf-8"))
        return subprocess.CompletedProcess(commande, code, sortie, "")

    monkeypatch.setattr(execution, "_run", faux_run)
    return appels


def _projet_de_test(tmp_path: Path) -> Path:
    _ecrire(tmp_path, "BACK/Api.Tests/Api.Tests.csproj", CSPROJ_TEST)
    return tmp_path


def test_un_test_rouge_rend_fail_et_le_nomme(tmp_path: Path, monkeypatch) -> None:
    appels = _simuler(monkeypatch, TRX_ROUGE, 1)
    sortie = dotnet.analyser(_projet_de_test(tmp_path))
    assert sortie.verdict == "FAIL"
    assert [f.classe for f in sortie.findings] == [classes.SUITE_ROUGE]
    message = sortie.findings[0].message
    assert "UnTest.Rouge" in message and "Values differ" in message and "2 test(s)" in message
    assert sortie.surface["inventorie"] == 1 and sortie.surface["exerce"] == 1
    commande = appels[0]
    assert commande[:2] == ["dotnet-simule", "test"]
    assert "--logger" in commande and "trx" in commande
    assert "--artifacts-path" in commande, "SDK 10 : la sortie de build sort du projet (G-1)"


def test_un_sdk_sans_artifacts_path_le_dit(tmp_path: Path, monkeypatch) -> None:
    vert = TRX_ROUGE.replace("Failed", "Passed")
    appels = _simuler(monkeypatch, vert, 0, version="7.0.400")
    sortie = dotnet.analyser(_projet_de_test(tmp_path))
    assert "--artifacts-path" not in appels[0]
    assert any("avant 8" in ligne and "G-1" in ligne for ligne in sortie.non_juge)


def test_tous_les_tests_verts_rendent_pass_avec_les_essais(tmp_path: Path, monkeypatch) -> None:
    _simuler(monkeypatch, TRX_ROUGE.replace('outcome="Failed"', 'outcome="Passed"'), 0)
    cible = _projet_de_test(tmp_path)
    sortie = dotnet.analyser(cible)
    assert sortie.verdict == "PASS" and sortie.findings == []
    assert sortie.surface["ratio"] == 1.0
    essais = dotnet.essais_de_la_cible(cible)
    assert essais is not None and {e.verdict for e in essais} == {"passant", "non_execute"}


def test_aucun_test_decouvert_avec_le_code_zero_n_est_pas_un_succes(
    tmp_path: Path, monkeypatch
) -> None:
    """Le défaut de TF-0605 chez `dotnet test` : « aucun test disponible » rend le code 0."""
    _simuler(monkeypatch, TRX_VIDE, 0, sortie="Aucun test n'est disponible dans X.dll")
    sortie = dotnet.analyser(_projet_de_test(tmp_path))
    verdict, motif = _verdict_motif(sortie)
    assert verdict == "SKIP" and "sans exécuter AUCUN test" in motif and "jamais un succès" in motif


def test_un_assemblage_bloque_par_la_politique_du_poste_est_un_skip_pas_un_fail(
    tmp_path: Path, monkeypatch
) -> None:
    """Mesuré le 03/12/2026 : code 1, zéro test, « stratégie de contrôle d'application »."""
    _simuler(monkeypatch, TRX_BLOQUE, 1)
    sortie = dotnet.analyser(_projet_de_test(tmp_path))
    verdict, motif = _verdict_motif(sortie)
    assert verdict == "SKIP" and sortie.findings == []
    assert "0x800711C7" in motif and dotnet.ENV_ARTEFACTS in motif


def test_une_erreur_de_compilation_sans_test_est_un_fail_de_suite_entiere(
    tmp_path: Path, monkeypatch
) -> None:
    _simuler(monkeypatch, None, 1, sortie="Program.cs(3,1): error CS1002: ; attendu\n")
    sortie = dotnet.analyser(_projet_de_test(tmp_path))
    assert sortie.verdict == "FAIL"
    (constat,) = sortie.findings
    assert constat.classe == classes.SUITE_ROUGE and "suite-entiere" in constat.id
    assert "error CS1002" in constat.message and "code 1" in constat.message


def test_un_delai_depasse_rend_delai_depasse(tmp_path: Path, monkeypatch) -> None:
    _simuler(monkeypatch, None, 0)

    def expire(_commande, **kw):
        execution._DEPASSEMENTS[(str(kw["banc"]), kw["quoi"])] = {"delai": 5, "duree": 5.2}

    monkeypatch.setattr(execution, "_run", expire)
    sortie = dotnet.analyser(_projet_de_test(tmp_path))
    motif = sortie.non_juge[-1]
    assert sortie.verdict == "DELAI_DEPASSE"
    assert dotnet.ENV_DELAI in motif and "FORGE_TESTS_DELAI_DOTNET_S=10" in motif


def test_sans_execution_declare_le_pan_ne_joue_rien(tmp_path: Path, monkeypatch) -> None:
    appels = _simuler(monkeypatch, TRX_ROUGE, 1)
    monkeypatch.setenv("FORGE_TESTS_SANS_EXECUTION", "1")
    sortie = dotnet.analyser(_projet_de_test(tmp_path))
    assert sortie.verdict == "SKIP" and appels == []


def test_les_essais_ne_se_lisent_jamais_sans_avoir_ete_joues(tmp_path: Path) -> None:
    """Un audit restreint à d autres pans ne lance pas `dotnet test` pour en lire les essais."""
    assert dotnet.essais_de_la_cible(_projet_de_test(tmp_path)) is None


# --- Le motif du pan `back` ne dit plus qu'il n'y a pas d'adaptateur .NET ----------------------
def test_le_motif_du_back_nomme_le_pan_dotnet(tmp_path: Path) -> None:
    _ecrire(tmp_path, "BACK/Api/Api.csproj", CSPROJ_API)
    motif = disposition.motif_pile_non_python(tmp_path)
    assert "back .NET reconnu" in motif and "pan `dotnet`" in motif
    assert "PAS d'adaptateur" not in motif and "n'est pas joué" not in motif


# --- Le cas exécuté réel : seulement si `dotnet` est installé et peut exécuter un test ---------
_TEST_VERT = (
    "using Xunit;\n"
    "public class UnTest { [Fact] public void Addition() => Assert.Equal(4, 2 + 2); }\n"
)
_TEST_ROUGE = (
    "using Xunit;\npublic class UnTest {\n"
    "  [Fact] public void Addition() => Assert.Equal(4, 2 + 2);\n"
    "  [Fact] public void Rouge() => Assert.Equal(5, 2 + 2);\n}\n"
)


def _projet_reel(racine: Path, version: str, source: str) -> Path:
    cadre = f"net{dotnet._majeure(version)}.0"
    _ecrire(racine, "Tests/Tests.csproj", (
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        f"<TargetFramework>{cadre}</TargetFramework><IsPackable>false</IsPackable></PropertyGroup>"
        '<ItemGroup><PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.12.0" />'
        '<PackageReference Include="xunit" Version="2.9.3" />'
        '<PackageReference Include="xunit.runner.visualstudio" Version="3.1.5" />'
        "</ItemGroup></Project>"
    ))
    _ecrire(racine, "Tests/UnTest.cs", source)
    return racine


def _jouer_pour_de_bon(racine: Path, monkeypatch):
    """Joue le vrai `dotnet test`. Un poste dont une stratégie de contrôle d'application refuse les
    assemblages construits (Smart App Control : mesuré intermittent le 03/12/2026) reçoit un second
    essai sous `C:\\tmp`, puis le test se saute en nommant l'obstacle, jamais en passant."""
    candidats: list[str | None] = [None] + (["C:/tmp"] if os.name == "nt" else [])
    dernier = None
    for parent in candidats:
        dotnet.oublier()
        if parent is None:
            monkeypatch.delenv(dotnet.ENV_ARTEFACTS, raising=False)
        elif Path(parent).is_dir():
            monkeypatch.setenv(dotnet.ENV_ARTEFACTS, parent)
        else:
            continue
        dernier = dotnet.analyser(racine)
        if dernier.verdict != "SKIP" or "contrôle d" not in dernier.non_juge[-1]:
            break
    if dernier is not None and dernier.verdict == "SKIP":
        pytest.skip(f"`dotnet test` ne s'exécute pas sur ce poste : {dernier.non_juge[-1][:300]}")
    return dernier


@pytest.fixture
def sdk_reel() -> str:
    _chemin, version, motif = dotnet.sonde_dotnet()
    if not version:
        pytest.skip(f"dotnet absent de ce poste : {motif}")
    return version


def test_reel_un_projet_vert_rend_pass(tmp_path: Path, monkeypatch, sdk_reel: str) -> None:
    racine = _projet_reel(tmp_path, sdk_reel, _TEST_VERT)
    sortie = _jouer_pour_de_bon(racine, monkeypatch)
    assert sortie.verdict == "PASS", sortie.non_juge[-3:]
    assert sortie.surface["cibles"][0]["tests_executes"] == 1
    assert sorted(p.name for p in (racine / "Tests").iterdir()) == ["Tests.csproj", "UnTest.cs"], (
        "G-1 : `dotnet test` ne doit rien déposer dans le projet audité (bin, obj)"
    )


def test_reel_le_meme_projet_rendu_rouge_rend_fail_et_nomme_le_test(
    tmp_path: Path, monkeypatch, sdk_reel: str
) -> None:
    racine = _projet_reel(tmp_path, sdk_reel, _TEST_ROUGE)
    sortie = _jouer_pour_de_bon(racine, monkeypatch)
    assert sortie.verdict == "FAIL", sortie.non_juge[-3:]
    (constat,) = sortie.findings
    assert constat.classe == classes.SUITE_ROUGE and "UnTest.Rouge" in constat.message
    assert re.search(r"2 test\(s\) exécuté\(s\)", constat.message)

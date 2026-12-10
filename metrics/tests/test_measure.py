"""Testes do script de métrica: régua do requisito 3 aplicada a pacotes sintéticos e à v1."""

import os
import sys
from fractions import Fraction
from pathlib import Path
from textwrap import dedent

import pytest

METRICS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(METRICS_DIR))

import measure  # noqa: E402

REPO = METRICS_DIR.parent


def make_package(root: Path, files: dict[str, str], name: str = "helpdesk") -> Path:
    pkg = root / name
    for rel, source in files.items():
        path = pkg / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dedent(source), encoding="utf-8")
    return pkg


def by_name(metrics):
    return {m.component: m for m in metrics}


def deps(pkg: Path) -> dict[str, set[str]]:
    """Ce como conjunto, reconstruído pela própria análise (para asserções legíveis)."""
    comps = measure.discover(pkg)
    names = set(comps)
    out = {}
    for comp in comps.values():
        tree = measure.ast.parse(comp.path.read_text(encoding="utf-8"))
        out[comp.name] = measure.dependencies_of(comp, tree, names, pkg.name)
    return out


# ------------------------------------------------------------ componentes


def test_componentes_incluem_subpastas_e_ignoram_init_e_pycache(tmp_path):
    pkg = make_package(tmp_path, {
        "__init__.py": "",
        "main.py": "",
        "adapters/__init__.py": "",
        "adapters/gateway.py": "",
        "adapters/deep/x.py": "",
        "__pycache__/main.cpython-312.py": "",
    })
    assert sorted(measure.discover(pkg)) == ["adapters.deep.x", "adapters.gateway", "main"]


# ------------------------------------------------------------ resolução de imports


def test_imports_relativos(tmp_path):
    pkg = make_package(tmp_path, {
        "__init__.py": "",
        "config.py": "",
        "schemas.py": "",
        "ports.py": "",
        "feature.py": "from . import config\nfrom .schemas import Ticket\n",
        "adapters/__init__.py": "",
        "adapters/gateway.py": "from ..ports import Gateway\nfrom .. import config\n",
        "adapters/other.py": "from .gateway import Client\n",
    })
    d = deps(pkg)
    assert d["feature"] == {"config", "schemas"}
    assert d["adapters.gateway"] == {"ports", "config"}
    assert d["adapters.other"] == {"adapters.gateway"}


def test_imports_absolutos_com_nome_do_pacote(tmp_path):
    pkg = make_package(tmp_path, {
        "__init__.py": "",
        "config.py": "",
        "adapters/__init__.py": "",
        "adapters/gateway.py": "",
        "a.py": "from helpdesk import config\n",
        "b.py": "import helpdesk.adapters.gateway\n",
        "c.py": "from helpdesk.adapters import gateway\n",
        "d.py": "from helpdesk.adapters.gateway import Client\n",
        "e.py": "import helpdesk.config as cfg\n",
    })
    d = deps(pkg)
    assert d["a"] == {"config"}
    assert d["b"] == {"adapters.gateway"}
    assert d["c"] == {"adapters.gateway"}
    assert d["d"] == {"adapters.gateway"}
    assert d["e"] == {"config"}


def test_ignora_stdlib_externas_e_nomes_que_nao_sao_componentes(tmp_path):
    pkg = make_package(tmp_path, {
        "__init__.py": "X = 1",
        "config.py": "",
        "ports/__init__.py": "class Gateway: ...",
        "a.py": dedent("""\
            import json, os.path
            from fastapi import FastAPI
            from openai import OpenAI
            import config            # sem prefixo do pacote: não resolve para o componente
            from helpdesk import X   # vem do __init__.py, que não é componente
            from .ports import Gateway  # idem: ports é pacote, Gateway mora no __init__
            from ... import fora     # sobe além da raiz
        """),
    })
    assert deps(pkg)["a"] == set()


def test_conta_cada_dependencia_uma_vez_e_nao_conta_a_si_mesmo(tmp_path):
    pkg = make_package(tmp_path, {
        "__init__.py": "",
        "config.py": "from . import config\n",
        "a.py": dedent("""\
            from . import config
            from .config import X, Y
            import helpdesk.config
            def f():
                from .config import Z   # import local também conta (mas é o mesmo componente)
        """),
    })
    d = deps(pkg)
    assert d["a"] == {"config"}
    assert d["config"] == set()


def test_import_dentro_de_type_checking_conta(tmp_path):
    pkg = make_package(tmp_path, {
        "__init__.py": "",
        "ports.py": "",
        "a.py": "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from .ports import P\n",
    })
    assert deps(pkg)["a"] == {"ports"}


# ------------------------------------------------------------ abstração


@pytest.mark.parametrize("source, total, abstract", [
    ("class A: ...", 1, 0),
    ("from typing import Protocol\nclass P(Protocol): ...", 1, 1),
    ("import typing\nclass P(typing.Protocol): ...", 1, 1),
    ("import typing as t\nclass P(t.Protocol): ...", 1, 1),
    ("from typing import Protocol as Proto\nclass P(Proto): ...", 1, 1),
    ("from typing import Protocol, TypeVar\nT = TypeVar('T')\nclass P(Protocol[T]): ...", 1, 1),
    ("from typing_extensions import Protocol\nclass P(Protocol): ...", 1, 1),
    ("from abc import ABC\nclass B(ABC): ...", 1, 1),
    ("import abc\nclass B(abc.ABC): ...", 1, 1),
    ("from abc import ABC as Base\nclass B(Base): ...", 1, 1),
    # não contam: metaclass, subclasse de abstrata do projeto, Protocol sem import do typing
    ("from abc import ABCMeta\nclass B(metaclass=ABCMeta): ...", 1, 0),
    ("from abc import ABC\nclass B(ABC): ...\nclass C(B): ...", 2, 1),
    ("class Protocol: ...\nclass P(Protocol): ...", 2, 0),
    # pydantic e classes aninhadas contam no total
    ("from pydantic import BaseModel\nclass M(BaseModel):\n    class Config: ...", 2, 0),
    ("x = 1", 0, 0),
])
def test_contagem_de_classes(source, total, abstract):
    tree = measure.ast.parse(dedent(source))
    assert measure.count_classes(tree) == (total, abstract)


# ------------------------------------------------------------ fórmulas e arredondamento


def test_formulas_i_a_d(tmp_path):
    pkg = make_package(tmp_path, {
        "__init__.py": "",
        "ports.py": "from typing import Protocol\nclass Gateway(Protocol): ...\nclass Value: ...\n",
        "adapter.py": "from .ports import Gateway\nclass Impl: ...\n",
        "feature.py": "from .ports import Gateway\n",
        "main.py": "from . import adapter, feature\n",
        "lonely.py": "",
    })
    m = by_name(measure.analyze(pkg))
    # ports: Ca=2 (adapter, feature), Ce=0 -> I=0; A=1/2 -> D=|0.5+0-1|=0.5
    assert (m["ports"].ca, m["ports"].ce, m["ports"].i, m["ports"].a, m["ports"].d) == \
        (2, 0, Fraction(0), Fraction(1, 2), Fraction(1, 2))
    # adapter: Ca=1 (main), Ce=1 -> I=1/2; A=0 -> D=1/2
    assert (m["adapter"].ca, m["adapter"].ce, m["adapter"].i, m["adapter"].d) == \
        (1, 1, Fraction(1, 2), Fraction(1, 2))
    # main: Ca=0, Ce=2 -> I=1, A=0 (sem classes) -> D=0
    assert (m["main"].ca, m["main"].ce, m["main"].i, m["main"].a, m["main"].d) == \
        (0, 2, Fraction(1), Fraction(0), Fraction(0))
    # sem dependências nem dependentes: I=0 por definição, D=1
    assert (m["lonely"].i, m["lonely"].d) == (Fraction(0), Fraction(1))


@pytest.mark.parametrize("value, text", [
    (Fraction(0), "0.00"),
    (Fraction(1), "1.00"),
    (Fraction(1, 3), "0.33"),
    (Fraction(2, 3), "0.67"),
    (Fraction(1, 8), "0.13"),     # meio-para-cima (round() do Python daria 0.12)
    (Fraction(5, 8), "0.63"),
    (Fraction(3, 4), "0.75"),
])
def test_arredondamento_duas_casas(value, text):
    assert measure.fmt(value) == text


def test_d_usa_valores_sem_arredondar(tmp_path):
    # Ce=1, Ca=2 -> I=1/3; A=1/3 -> D=|1/3+1/3-1| = 1/3 -> 0.33 (com I e A já arredondados daria 0.34)
    pkg = make_package(tmp_path, {
        "__init__.py": "",
        "core.py": dedent("""\
            from abc import ABC
            from .base import B
            class A1(ABC): ...
            class C1: ...
            class C2: ...
        """),
        "base.py": "",
        "u1.py": "from . import core\n",
        "u2.py": "from . import core\n",
    })
    core = by_name(measure.analyze(pkg))["core"]
    assert (measure.fmt(core.i), measure.fmt(core.a), measure.fmt(core.d)) == ("0.33", "0.33", "0.33")


def test_zona_de_dor():
    mk = lambda i, a: measure.Metrics("x", 0, 0, Fraction(i), Fraction(a), abs(Fraction(a) + Fraction(i) - 1))
    assert measure.in_zone_of_pain(mk(0, 0))
    assert measure.in_zone_of_pain(mk(Fraction(1, 5), 0))
    assert not measure.in_zone_of_pain(mk(Fraction(1, 2), 0))   # I não é < 0,5
    assert not measure.in_zone_of_pain(mk(0, Fraction(1, 2)))   # A não é < 0,5
    assert not measure.in_zone_of_pain(mk(Fraction(2, 5), Fraction(2, 5)))  # D = 0,2


# ------------------------------------------------------------ análise estática e saídas


def test_nao_importa_nem_executa_os_modulos(tmp_path):
    pkg = make_package(tmp_path, {
        "__init__.py": "raise RuntimeError('__init__ executado')",
        "boom.py": "import os\nos._exit(99)\nraise RuntimeError('executado')\n",
        "needs_env.py": "import os\nKEY = os.environ['NAO_EXISTE']\nfrom . import boom\n",
    })
    m = by_name(measure.analyze(pkg))
    assert (m["needs_env"].ce, m["boom"].ca) == (1, 1)


def test_cli_grava_csv_com_cabecalho_exato_e_svg(tmp_path):
    pkg = make_package(tmp_path, {"__init__.py": "", "a.py": "from . import b\n", "b.py": ""})
    out = tmp_path / "results"
    assert measure.main([str(pkg), "--name", "exemplo", "--out", str(out)]) == 0
    lines = (out / "exemplo.csv").read_text(encoding="utf-8").splitlines()
    assert lines == ["component,ca,ce,i,a,d", "a,0,1,1.00,0.00,0.00", "b,1,0,0.00,0.00,1.00"]
    svg = (out / "exemplo.svg").read_text(encoding="utf-8")
    assert svg.startswith("<svg") and "Main Sequence" in svg
    assert f'x1="{70}" y1="{70}" x2="{70 + 520}" y2="{70 + 520}"' in svg  # reta (I=0,A=1)->(I=1,A=0)


def test_pacote_com_outro_nome_via_package(tmp_path):
    pkg = make_package(tmp_path, {"__init__.py": "", "a.py": "from helpdesk import b\n", "b.py": ""},
                       name="checkout")
    assert by_name(measure.analyze(pkg))["a"].ce == 0
    assert by_name(measure.analyze(pkg, package="helpdesk"))["a"].ce == 1


# ------------------------------------------------------------ v1 recebida (calculada à mão)

V1_EXPECTED = """\
component,ca,ce,i,a,d
classification,1,3,0.75,0.00,0.25
config,6,0,0.00,0.00,1.00
extraction,1,3,0.75,0.00,0.25
llm,4,1,0.20,0.00,0.80
main,0,5,1.00,0.00,0.00
report,1,4,0.80,0.00,0.20
schemas,5,0,0.00,0.00,1.00
suggestion,1,3,0.75,0.00,0.25
tickets,1,1,0.50,0.00,0.50
"""


def test_v1_bate_com_o_calculo_manual(tmp_path):
    """Mede a v1 (por padrão app/helpdesk; depois da refatoração, aponte V1_PATH para um
    worktree da tag v1-coupled, ex.: V1_PATH=../v1/app/helpdesk)."""
    v1 = Path(os.environ.get("V1_PATH", REPO / "app/helpdesk"))
    config = v1 / "config.py"
    if not config.exists() or 'CLASSIFICATION_MODEL = "gpt-fake-large"' not in config.read_text(encoding="utf-8"):
        pytest.skip(f"{v1} não é a v1 recebida; defina V1_PATH para um checkout da v1-coupled")
    measure.main([str(v1), "--name", "v1", "--out", str(tmp_path)])
    assert (tmp_path / "v1.csv").read_text(encoding="utf-8") == V1_EXPECTED

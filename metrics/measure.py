"""Mede acoplamento (Ca, Ce, I, A, D) dos componentes de um pacote Python por análise estática.

Uso:
    python metrics/measure.py <caminho/para/app/helpdesk> --name <nome>

Grava <out>/<name>.csv (cabeçalho exato `component,ca,ce,i,a,d`) e <out>/<name>.svg
(gráfico A × I com a Main Sequence). <out> padrão: metrics/results/ ao lado deste script,
de modo que o script de uma branch pode medir o checkout de outra (ex.: um git worktree).

Régua (requisito 3 do desafio):
- Componente: cada módulo .py do pacote, incluindo subpastas, exceto __init__.py,
  identificado pelo caminho com pontos relativo à raiz do pacote (ex.: adapters.gateway).
- Dependência: um import, relativo ou absoluto, que resolve para OUTRO componente.
  Bibliotecas externas e da biblioteca padrão não contam. Cada componente conta uma vez.
- Ca: quantos componentes importam este. Ce: quantos este importa.
- I = Ce / (Ce + Ca), ou 0 quando ambos são zero.
- A = classes abstratas / total de classes do módulo, ou 0 sem classes. Abstrata é a classe
  que herda de typing.Protocol ou abc.ABC.
- D = |A + I - 1|. Valores arredondados para 2 casas.

Decisões de interpretação (explícitas para que a medição seja reproduzível):
- Nenhum módulo analisado é importado nem executado: tudo é feito com `ast`.
- Imports absolutos contam quando começam pelo nome do pacote (o nome da pasta medida,
  ou --package). `import x` sem o prefixo do pacote é tratado como externo.
- `from P import n`: se P.n é um componente, a dependência é P.n; senão, se P é um
  componente, a dependência é P (n é um atributo de P). Se P é um pacote, o nome vem do
  __init__.py, que não é componente, e o import não conta.
- `import P.Q.R`: conta o prefixo mais longo que é um componente.
- Todo import do arquivo conta, inclusive dentro de funções ou de `if TYPE_CHECKING:`.
- Classe abstrata: herança DIRETA de typing.Protocol / typing_extensions.Protocol (também
  na forma Protocol[T]) ou abc.ABC, resolvendo aliases (`import typing as t`,
  `from abc import ABC as Base`). Subclasse de uma classe do projeto não é contada como
  abstrata. O total de classes inclui classes aninhadas.
- Contas feitas com frações exatas; D usa I e A sem arredondar; o arredondamento final é
  meio-para-cima (0.125 -> 0.13).
"""

from __future__ import annotations

import argparse
import ast
import csv
import sys
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from pathlib import Path

HEADER = ["component", "ca", "ce", "i", "a", "d"]
ABSTRACT_BASES = {"typing.Protocol", "typing_extensions.Protocol", "abc.ABC"}


@dataclass
class Component:
    name: str
    path: Path
    is_package_init: bool = False
    deps: set[str] = field(default_factory=set)
    classes: int = 0
    abstract_classes: int = 0


@dataclass(frozen=True)
class Metrics:
    component: str
    ca: int
    ce: int
    i: Fraction
    a: Fraction
    d: Fraction


# ---------------------------------------------------------------- descoberta


def discover(root: Path) -> dict[str, Component]:
    """Todos os módulos .py sob `root` (subpastas incluídas), exceto __init__.py."""
    components: dict[str, Component] = {}
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if path.name == "__init__.py" or any(part == "__pycache__" for part in rel.parts):
            continue
        name = ".".join(rel.with_suffix("").parts)
        components[name] = Component(name=name, path=path)
    return components


# ---------------------------------------------------------------- dependências


def _module_package(name: str) -> list[str]:
    """Partes do pacote que contém o módulo `name` (a.b.c -> [a, b])."""
    return name.split(".")[:-1]


def resolve_from_base(current: str, level: int, module: str | None, package: str) -> list[str] | None:
    """Partes (relativas à raiz) do alvo de `from <...> import`, ou None se for externo."""
    if level > 0:
        base = _module_package(current)
        up = level - 1
        if up > len(base):
            return None  # sobe além da raiz do pacote: fora do código medido
        base = base[: len(base) - up]
        return base + (module.split(".") if module else [])
    if not module:
        return None
    parts = module.split(".")
    if parts[0] != package:
        return None  # biblioteca padrão ou externa
    return parts[1:]


def dependencies_of(comp: Component, tree: ast.AST, names: set[str], package: str) -> set[str]:
    deps: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = resolve_from_base(comp.name, node.level, node.module, package)
            if base is None:
                continue
            base_name = ".".join(base)
            for alias in node.names:
                candidate = ".".join(base + [alias.name]) if alias.name != "*" else None
                if candidate and candidate in names:
                    deps.add(candidate)
                elif base_name in names:
                    deps.add(base_name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] != package:
                    continue
                rel = parts[1:]
                for size in range(len(rel), 0, -1):
                    candidate = ".".join(rel[:size])
                    if candidate in names:
                        deps.add(candidate)
                        break
    deps.discard(comp.name)
    return deps


# ---------------------------------------------------------------- abstração


def import_aliases(tree: ast.AST) -> dict[str, str]:
    """Nome local -> nome qualificado, a partir dos imports do módulo."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    top = alias.name.split(".")[0]
                    aliases[top] = top
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return aliases


def qualified_name(expr: ast.expr, aliases: dict[str, str]) -> str | None:
    if isinstance(expr, ast.Subscript):  # Protocol[T]
        return qualified_name(expr.value, aliases)
    if isinstance(expr, ast.Name):
        return aliases.get(expr.id)
    if isinstance(expr, ast.Attribute):
        owner = qualified_name(expr.value, aliases)
        return f"{owner}.{expr.attr}" if owner else None
    return None


def count_classes(tree: ast.AST) -> tuple[int, int]:
    aliases = import_aliases(tree)
    total = abstract = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            total += 1
            if any(qualified_name(base, aliases) in ABSTRACT_BASES for base in node.bases):
                abstract += 1
    return total, abstract


# ---------------------------------------------------------------- métricas


def analyze(root: Path, package: str | None = None) -> list[Metrics]:
    root = Path(root).resolve()
    if not root.is_dir():
        raise SystemExit(f"pasta não encontrada: {root}")
    package = package or root.name
    components = discover(root)
    names = set(components)
    for comp in components.values():
        tree = ast.parse(comp.path.read_text(encoding="utf-8"), filename=str(comp.path))
        comp.deps = dependencies_of(comp, tree, names, package)
        comp.classes, comp.abstract_classes = count_classes(tree)

    afferent = {name: 0 for name in names}
    for comp in components.values():
        for dep in comp.deps:
            afferent[dep] += 1

    result = []
    for name in sorted(names):
        comp = components[name]
        ca, ce = afferent[name], len(comp.deps)
        i = Fraction(ce, ce + ca) if ce + ca else Fraction(0)
        a = Fraction(comp.abstract_classes, comp.classes) if comp.classes else Fraction(0)
        d = abs(a + i - 1)
        result.append(Metrics(name, ca, ce, i, a, d))
    return result


def fmt(value: Fraction) -> str:
    exact = Decimal(value.numerator) / Decimal(value.denominator)
    return str(exact.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def in_zone_of_pain(m: Metrics) -> bool:
    """Critério do desafio: A < 0,5, I < 0,5 e D >= 0,5 (sobre os valores arredondados)."""
    a, i, d = (Decimal(fmt(x)) for x in (m.a, m.i, m.d))
    return a < Decimal("0.5") and i < Decimal("0.5") and d >= Decimal("0.5")


# ---------------------------------------------------------------- saídas


def write_csv(metrics: list[Metrics], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(HEADER)
        for m in metrics:
            writer.writerow([m.component, m.ca, m.ce, fmt(m.i), fmt(m.a), fmt(m.d)])


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _points_and_labels(metrics: list[Metrics], x, y) -> list[str]:
    """Um ponto por coordenada e um rótulo por componente, empurrado para cima até não colidir."""
    char_w, line_h = 6.8, 14
    coords = sorted({(fmt(m.i), fmt(m.a)) for m in metrics}, key=lambda c: (float(c[1]), float(c[0])))
    out, boxes = [], []
    for i_txt, a_txt in coords:
        px, py = x(float(i_txt)), y(float(a_txt))
        out.append(f'<circle cx="{px}" cy="{py}" r="5" fill="#d93025" stroke="white"/>')
        boxes.append((px - 6, py - 6, px + 6, py + 6))
    for i_txt, a_txt in coords:
        px, py = x(float(i_txt)), y(float(a_txt))
        for comp in sorted(m.component for m in metrics if (fmt(m.i), fmt(m.a)) == (i_txt, a_txt)):
            w = char_w * len(comp)
            left = px + 8 if px + 8 + w <= x(1) else px - 8 - w
            base = py - 8
            while any(left < bx2 and left + w > bx1 and base - line_h + 3 < by2 and base + 3 > by1
                      for bx1, by1, bx2, by2 in boxes):
                base -= line_h
            boxes.append((left, base - line_h + 3, left + w, base + 3))
            if py - 8 - base > line_h:  # rótulo deslocado: linha guia até o ponto
                lx = left if left > px else left + w
                out.append(f'<line x1="{px}" y1="{py}" x2="{lx}" y2="{base - 4}" stroke="#999" stroke-width="0.7"/>')
            out.append(f'<text x="{left:.1f}" y="{base:.1f}">{_esc(comp)}</text>')
    return out


def render_svg(metrics: list[Metrics], title: str) -> str:
    """Gráfico A (eixo y) × I (eixo x), com a Main Sequence A + I = 1 e as zonas de dor e inutilidade."""
    size, margin = 520, 70
    width, height = size + 2 * margin + 220, size + 2 * margin

    def x(value: float) -> float:
        return margin + value * size

    def y(value: float) -> float:
        return margin + (1 - value) * size

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="sans-serif" font-size="12">',
        f'<rect width="{width}" height="{height}" fill="white"/>',
        f'<text x="{margin}" y="{margin - 40}" font-size="16" font-weight="bold">{_esc(title)}</text>',
        # zonas (D >= 0,5 nos cantos): dor (0,0) e inutilidade (1,1)
        f'<polygon points="{x(0)},{y(0)} {x(0.5)},{y(0)} {x(0)},{y(0.5)}" fill="#f4c7c3" opacity="0.7"/>',
        f'<polygon points="{x(1)},{y(1)} {x(0.5)},{y(1)} {x(1)},{y(0.5)}" fill="#fce8b2" opacity="0.7"/>',
        f'<text x="{x(0.03)}" y="{y(0.3)}" fill="#a50e0e">zona de dor</text>',
        f'<text x="{x(0.98)}" y="{y(0.95)}" fill="#8a6100" text-anchor="end">zona de inutilidade</text>',
        f'<rect x="{x(0)}" y="{y(1)}" width="{size}" height="{size}" fill="none" stroke="#444"/>',
    ]
    for tick in range(0, 11, 2):
        v = tick / 10
        out.append(f'<line x1="{x(v)}" y1="{y(0)}" x2="{x(v)}" y2="{y(0) + 5}" stroke="#444"/>')
        out.append(f'<text x="{x(v)}" y="{y(0) + 20}" text-anchor="middle">{v:.1f}</text>')
        out.append(f'<line x1="{x(0) - 5}" y1="{y(v)}" x2="{x(0)}" y2="{y(v)}" stroke="#444"/>')
        out.append(f'<text x="{x(0) - 9}" y="{y(v) + 4}" text-anchor="end">{v:.1f}</text>')
    out += [
        f'<line x1="{x(0)}" y1="{y(1)}" x2="{x(1)}" y2="{y(0)}" stroke="#1a73e8" stroke-width="2" '
        f'stroke-dasharray="6 4"/>',
        f'<text x="{x(0.52)}" y="{y(0.52) - 6}" fill="#1a73e8">Main Sequence (A + I = 1)</text>',
        f'<text x="{x(0.5)}" y="{y(0) + 45}" text-anchor="middle" font-size="14">Instabilidade (I)</text>',
        f'<text x="{x(0) - 45}" y="{y(0.5)}" text-anchor="middle" font-size="14" '
        f'transform="rotate(-90 {x(0) - 45} {y(0.5)})">Abstração (A)</text>',
    ]
    out += _points_and_labels(metrics, x, y)
    # tabela lateral
    tx, ty = x(1) + 30, y(1) + 10
    out.append(f'<text x="{tx}" y="{ty}" font-weight="bold">component  I  A  D</text>')
    for n, m in enumerate(metrics, start=1):
        flag = " *" if in_zone_of_pain(m) else ""
        out.append(f'<text x="{tx}" y="{ty + 16 * n}">{_esc(m.component)}  '
                   f'{fmt(m.i)}  {fmt(m.a)}  {fmt(m.d)}{flag}</text>')
    out.append(f'<text x="{tx}" y="{ty + 16 * (len(metrics) + 2)}" fill="#a50e0e">* zona de dor</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("path", type=Path, help="pasta do pacote a medir (ex.: app/helpdesk)")
    parser.add_argument("--name", required=True, help="nome da medição (ex.: v1-coupled, v2-decoupled, main)")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "results",
                        help="pasta de saída (padrão: metrics/results)")
    parser.add_argument("--package", help="nome do pacote para imports absolutos (padrão: nome da pasta)")
    args = parser.parse_args(argv)

    metrics = analyze(args.path, args.package)
    csv_path = args.out / f"{args.name}.csv"
    svg_path = args.out / f"{args.name}.svg"
    write_csv(metrics, csv_path)
    svg_path.write_text(render_svg(metrics, f"{args.name}: A × I"), encoding="utf-8")

    print(",".join(HEADER))
    for m in metrics:
        flag = "  <- zona de dor" if in_zone_of_pain(m) else ""
        print(f"{m.component},{m.ca},{m.ce},{fmt(m.i)},{fmt(m.a)},{fmt(m.d)}{flag}")
    print(f"\n{csv_path}\n{svg_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

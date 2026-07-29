"""O wheel tem que levar a UI, não só o código.

Templates e assets são resolvidos por caminho relativo ao pacote. Na árvore de
desenvolvimento (`pip install -e`) eles sempre existem, então nenhum teste os
enxergava faltar. Na instalação não-editável — a imagem Docker — o que não estiver
declarado em `[tool.setuptools.package-data]` simplesmente não é copiado: o mount de
`/static` estoura na importação de `webapp.main` e o container entra em restart loop.

É a mesma família de bug que o resto da suíte persegue: o `doctor` respondia "ok" de
dentro de um container cuja UI estava 100% indisponível. Este teste falha na árvore,
onde o arquivo é adicionado, e não no build.
"""

from __future__ import annotations

import glob
import sys
import tomllib
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_PKG = _ROOT / "src" / "health_buddy"

# Extensões que são código/artefato de build, não dado a ser empacotado.
_IGNORED_SUFFIXES = {".py", ".pyc", ".pyo"}
_IGNORED_DIRS = {"__pycache__"}


def _declared_patterns() -> list[str]:
    with (_ROOT / "pyproject.toml").open("rb") as fh:
        data = tomllib.load(fh)
    return data["tool"]["setuptools"]["package-data"]["health_buddy"]


def _asset_files() -> list[Path]:
    """Todo arquivo não-Python dentro do pacote — o que precisa ser declarado."""
    return sorted(
        p
        for p in _PKG.rglob("*")
        if p.is_file()
        and p.suffix not in _IGNORED_SUFFIXES
        and not any(part in _IGNORED_DIRS for part in p.parts)
    )


def _incluidos(patterns: list[str]) -> set[str]:
    """Expande os padrões como setuptools expande: `glob` com `recursive=True`.

    Reimplementar a semântica à mão erra: em `glob`, `templates/**/*.html` também casa
    `templates/x.html` (o `**` cobre zero diretórios), o que `fnmatch` não reproduz.
    """
    encontrados: set[str] = set()
    for pat in patterns:
        for hit in glob.glob(pat, root_dir=_PKG, recursive=True):
            if (_PKG / hit).is_file():
                encontrados.add(Path(hit).as_posix())
    return encontrados


@pytest.mark.skipif(sys.version_info < (3, 11), reason="tomllib exige 3.11+")
def test_todo_asset_do_pacote_esta_declarado_em_package_data() -> None:
    """Arquivo novo de UI sem declaração falha aqui, não em produção."""
    incluidos = _incluidos(_declared_patterns())
    faltando = [
        p.relative_to(_PKG).as_posix()
        for p in _asset_files()
        if p.relative_to(_PKG).as_posix() not in incluidos
    ]
    assert not faltando, (
        "assets fora de [tool.setuptools.package-data]; não entram no wheel e a UI "
        f"cai na instalação não-editável: {faltando}"
    )


def test_templates_e_estaticos_existem_e_estao_cobertos() -> None:
    """Guarda contra o teste acima passar por vacuidade (assets renomeados/movidos)."""
    relativos = {p.relative_to(_PKG).as_posix() for p in _asset_files()}

    templates = {r for r in relativos if r.startswith("webapp/templates/")}
    estaticos = {r for r in relativos if r.startswith("webapp/static/")}

    assert "webapp/templates/base.html" in templates
    assert "webapp/templates/login.html" in templates
    assert estaticos, "nenhum asset estático encontrado — o mount de /static exige o diretório"

    incluidos = _incluidos(_declared_patterns())
    for alvo in sorted(templates | estaticos):
        assert alvo in incluidos, f"{alvo} não é coberto por package-data"

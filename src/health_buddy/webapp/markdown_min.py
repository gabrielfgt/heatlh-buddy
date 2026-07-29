"""Conversor Markdown→HTML mínimo para o relatório do GPT (sem dependências).

Cobre o subconjunto usado nos relatórios: títulos (#, ##, ###), negrito, itens de
lista, citação (>), regra horizontal e parágrafos. Escapa HTML por segurança.
"""

from __future__ import annotations

import html
import re

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_CODE = re.compile(r"`([^`]+?)`")


def _inline(text: str) -> str:
    text = html.escape(text)
    text = _BOLD.sub(r"<strong>\1</strong>", text)
    text = _CODE.sub(r'<code class="hb-code">\1</code>', text)
    return text


def render_markdown(md: str) -> str:
    lines = md.split("\n")
    out: list[str] = []
    in_list = False

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            close_list()
            continue
        if line.startswith("### "):
            close_list(); out.append(f"<h4>{_inline(line[4:])}</h4>")
        elif line.startswith("## "):
            close_list(); out.append(f"<h3>{_inline(line[3:])}</h3>")
        elif line.startswith("# "):
            close_list(); out.append(f"<h2>{_inline(line[2:])}</h2>")
        elif line.startswith("> "):
            close_list(); out.append(f'<blockquote class="hb-quote">{_inline(line[2:])}</blockquote>')
        elif line.strip() in {"---", "***"}:
            close_list(); out.append("<hr>")
        elif line.lstrip().startswith("- "):
            if not in_list:
                out.append('<ul class="hb-md-list">'); in_list = True
            out.append(f"<li>{_inline(line.lstrip()[2:])}</li>")
        else:
            close_list(); out.append(f"<p>{_inline(line)}</p>")
    close_list()
    return "\n".join(out)

"""Tailorable regions in the master resume.

Mark them in resume_1page.tex / resume_2page.tex like this (everything outside stays byte-for-byte):

    %%TAILOR summary paragraph
    Applied AI engineer with ...
    %%END
    %%TAILOR exl bullets max=4
    \\item Built ...
    %%END
"""
import re
from dataclasses import dataclass

BLOCK = re.compile(r"^%%TAILOR[ \t]+(\w+)[ \t]+(bullets|paragraph)(?:[ \t]+max=(\d+))?[ \t]*\n(.*?)\n?^%%END[ \t]*$",
                   re.DOTALL | re.MULTILINE)
_ESC = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
        "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


@dataclass
class Block:
    id: str
    kind: str
    max_items: int
    content: str
    span: tuple[int, int]


def escape(text: str) -> str:
    return "".join(_ESC.get(c, c) for c in text)


def parse_blocks(tex: str) -> list[Block]:
    return [Block(m.group(1), m.group(2), int(m.group(3) or 99), m.group(4), m.span()) for m in BLOCK.finditer(tex)]


def render_block(block: Block, texts: list[str]) -> str:
    marker = f"%%TAILOR {block.id} {block.kind}" + (f" max={block.max_items}" if block.max_items != 99 else "")
    if block.kind == "bullets":
        # keep the master's own bullet macro (for example \resumeBullet{...}) so the layout is unchanged
        wrap = (lambda t: r"\resumeBullet{" + escape(t) + "}") if r"\resumeBullet{" in block.content else (lambda t: r"\item " + escape(t))
        body = "\n".join(wrap(t) for t in texts)
    else:
        body = escape(" ".join(texts))
    return f"{marker}\n{body}\n%%END"


def apply_blocks(tex: str, replacements: dict[str, list[str]]) -> str:
    """Replace blocks that have new texts; leave the rest as in the master."""
    out, pos = [], 0
    for b in parse_blocks(tex):
        out.append(tex[pos:b.span[0]])
        out.append(render_block(b, replacements[b.id]) if replacements.get(b.id) else tex[b.span[0]:b.span[1]])
        pos = b.span[1]
    out.append(tex[pos:])
    return "".join(out)

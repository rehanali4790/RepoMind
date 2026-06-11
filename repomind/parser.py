"""Symbol extraction via tree-sitter. One engine, many languages."""
from __future__ import annotations

from dataclasses import dataclass, field

import importlib
from functools import lru_cache

import tree_sitter

from .ingest import SourceFile

# language name -> (pip module, language() attr arg)
GRAMMAR_MODULES = {
    "python": ("tree_sitter_python", None),
    "javascript": ("tree_sitter_javascript", None),
    "typescript": ("tree_sitter_typescript", "language_typescript"),
    "tsx": ("tree_sitter_typescript", "language_tsx"),
    "go": ("tree_sitter_go", None),
    "rust": ("tree_sitter_rust", None),
    "java": ("tree_sitter_java", None),
    "ruby": ("tree_sitter_ruby", None),
    "c": ("tree_sitter_c", None),
    "cpp": ("tree_sitter_cpp", None),
    "csharp": ("tree_sitter_c_sharp", None),
    "php": ("tree_sitter_php", "language_php"),
}


@lru_cache(maxsize=None)
def get_parser(language: str) -> tree_sitter.Parser:
    mod_name, attr = GRAMMAR_MODULES[language]
    mod = importlib.import_module(mod_name)
    lang_fn = getattr(mod, attr or "language")
    return tree_sitter.Parser(tree_sitter.Language(lang_fn()))

# node types that define symbols, per language
DEF_NODES = {
    "python": {
        "function_definition": "function",
        "class_definition": "class",
    },
    "javascript": {
        "function_declaration": "function",
        "class_declaration": "class",
        "method_definition": "method",
        "arrow_function": "function",
        "generator_function_declaration": "function",
    },
    "typescript": {
        "function_declaration": "function",
        "class_declaration": "class",
        "method_definition": "method",
        "interface_declaration": "interface",
        "arrow_function": "function",
        "type_alias_declaration": "type",
        "enum_declaration": "enum",
    },
    "go": {
        "function_declaration": "function",
        "method_declaration": "method",
        "type_declaration": "type",
    },
    "rust": {
        "function_item": "function",
        "struct_item": "struct",
        "enum_item": "enum",
        "trait_item": "trait",
        "impl_item": "impl",
    },
    "java": {
        "method_declaration": "method",
        "class_declaration": "class",
        "interface_declaration": "interface",
        "enum_declaration": "enum",
    },
    "ruby": {"method": "method", "class": "class", "module": "module"},
    "c": {"function_definition": "function", "struct_specifier": "struct"},
    "cpp": {
        "function_definition": "function",
        "class_specifier": "class",
        "struct_specifier": "struct",
    },
    "csharp": {
        "method_declaration": "method",
        "class_declaration": "class",
        "interface_declaration": "interface",
    },
    "php": {"function_definition": "function", "class_declaration": "class", "method_declaration": "method"},
}
DEF_NODES["tsx"] = DEF_NODES["typescript"]

IMPORT_NODES = {
    "python": {"import_statement", "import_from_statement"},
    "javascript": {"import_statement"},
    "typescript": {"import_statement"},
    "tsx": {"import_statement"},
    "go": {"import_declaration"},
    "rust": {"use_declaration"},
    "java": {"import_declaration"},
    "ruby": set(),
    "c": {"preproc_include"},
    "cpp": {"preproc_include"},
    "csharp": {"using_directive"},
    "php": set(),
}

CALL_NODES = {
    "python": "call",
    "javascript": "call_expression",
    "typescript": "call_expression",
    "tsx": "call_expression",
    "go": "call_expression",
    "rust": "call_expression",
    "java": "method_invocation",
    "ruby": "call",
    "c": "call_expression",
    "cpp": "call_expression",
    "csharp": "invocation_expression",
    "php": "function_call_expression",
}


@dataclass
class Symbol:
    name: str
    kind: str            # function | class | method | ...
    file: str
    language: str
    start_line: int      # 1-based
    end_line: int
    code: str
    parent: str | None = None       # enclosing class/symbol name
    calls: list[str] = field(default_factory=list)  # names called inside body
    docstring: str | None = None

    @property
    def qualname(self) -> str:
        base = f"{self.parent}.{self.name}" if self.parent else self.name
        return f"{self.file}::{base}"


@dataclass
class FileSymbols:
    file: str
    language: str
    sha: str
    symbols: list[Symbol]
    imports: list[str]   # raw import targets (module names / paths)


def _node_text(node, src: bytes) -> str:
    return src[node.start_byte:node.end_byte].decode("utf-8", errors="ignore")


def _find_name(node, src: bytes) -> str | None:
    # most grammars expose a 'name' field
    n = node.child_by_field_name("name")
    if n is not None:
        return _node_text(n, src)
    # fallback: first identifier child
    for c in node.children:
        if "identifier" in c.type or c.type == "type_identifier":
            return _node_text(c, src)
    return None


def _call_name(node, src: bytes, language: str) -> str | None:
    fn = node.child_by_field_name("function") or node.child_by_field_name("method")
    if fn is None and node.children:
        fn = node.children[0]
    if fn is None:
        return None
    text = _node_text(fn, src)
    # attribute access: keep last segment ("self.db.save" -> "save")
    for sep in (".", "::", "->"):
        if sep in text:
            text = text.split(sep)[-1]
    text = text.strip()
    return text if text and len(text) < 80 else None


def _extract_imports(node, src: bytes, language: str) -> list[str]:
    text = _node_text(node, src)
    out: list[str] = []
    if language == "python":
        t = text.replace("import ", " ").replace("from ", " ")
        for part in t.replace(",", " ").split():
            if part not in ("as", "*") and part.isidentifier() or "." in part:
                out.append(part.split(" as ")[0])
        # cleaner: take module of `from X import ...`
        if text.startswith("from "):
            out = [text.split()[1]]
        elif text.startswith("import "):
            out = [p.strip().split(" as ")[0] for p in text[7:].split(",")]
    elif language in ("javascript", "typescript", "tsx"):
        if "from" in text:
            seg = text.split("from")[-1].strip().strip(";").strip("'\"")
            out = [seg]
        elif "import" in text and ("'" in text or '"' in text):
            seg = text.split("import")[-1].strip().strip(";").strip("'\"")
            out = [seg]
    elif language in ("go", "java", "csharp", "rust"):
        seg = text.split()[-1].strip(';"')
        out = [seg]
    elif language in ("c", "cpp"):
        seg = text.replace("#include", "").strip().strip('<>"')
        out = [seg]
    return [o for o in out if o]


def _python_docstring(node, src: bytes) -> str | None:
    body = node.child_by_field_name("body")
    if body and body.children:
        first = body.children[0]
        if first.type == "expression_statement" and first.children:
            s = first.children[0]
            if s.type == "string":
                return _node_text(s, src).strip("\"' \n")[:500]
    return None


def parse_file(sf: SourceFile) -> FileSymbols | None:
    try:
        parser = get_parser(sf.language)
    except Exception:
        return None
    src = sf.content.encode("utf-8", errors="ignore")
    tree = parser.parse(src)

    defs = DEF_NODES.get(sf.language, {})
    import_types = IMPORT_NODES.get(sf.language, set())
    call_type = CALL_NODES.get(sf.language)

    symbols: list[Symbol] = []
    imports: list[str] = []

    def collect_calls(node) -> list[str]:
        found: list[str] = []
        stack = [node]
        while stack:
            n = stack.pop()
            if n.type == call_type:
                name = _call_name(n, src, sf.language)
                if name:
                    found.append(name)
            stack.extend(n.children)
        return found

    def visit(node, parent_name: str | None):
        if node.type in import_types:
            imports.extend(_extract_imports(node, src, sf.language))
        kind = defs.get(node.type)
        new_parent = parent_name
        if kind:
            name = _find_name(node, src)
            if name:
                sym = Symbol(
                    name=name,
                    kind=kind,
                    file=sf.path,
                    language=sf.language,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    code=_node_text(node, src),
                    parent=parent_name,
                    calls=collect_calls(node),
                    docstring=_python_docstring(node, src) if sf.language == "python" else None,
                )
                symbols.append(sym)
                if kind in ("class", "struct", "interface", "module", "impl", "trait"):
                    new_parent = name
        for c in node.children:
            visit(c, new_parent)

    visit(tree.root_node, None)
    return FileSymbols(file=sf.path, language=sf.language, sha=sf.sha, symbols=symbols, imports=imports)

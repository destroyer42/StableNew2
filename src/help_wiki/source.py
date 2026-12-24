"""What the help scan keeps of a source file: its functions, their calls, loops and assignments (HELP-WIKI HW-2)."""

from __future__ import annotations

import ast
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple


@dataclass(frozen=True)
class Source:
    """A value the scan cannot work out: the words of the code that give it."""

    text: str

    @property
    def name(self) -> str:
        return self.text.rsplit(".", 1)[-1]


class Row(dict[str, Any]):
    """A dataclass row of a table in the code."""

    __hash__ = object.__hash__  # type: ignore[assignment]


def compared(how: ast.cmpop, left: Any, right: Any, unknown: Source) -> Any:
    if isinstance(left, Source) or isinstance(right, Source):
        return unknown
    if isinstance(how, ast.In | ast.NotIn):
        if not isinstance(right, tuple | dict | str) or any(
            isinstance(one, Source) for one in right
        ):
            return unknown
        return (left in right) is isinstance(how, ast.In)
    if isinstance(how, ast.Eq | ast.NotEq | ast.Is | ast.IsNot):
        return (left == right) is isinstance(how, ast.Eq | ast.Is)
    return unknown


Function = ast.FunctionDef | ast.AsyncFunctionDef
Env = Mapping[str, Any]


class Made(NamedTuple):
    """A call, the loops and conditions it stands in, what its result is assigned to, and the label just before it."""

    call: ast.Call
    around: tuple[ast.For | ast.comprehension | Test, ...]
    target: str
    label: ast.expr | None


class Test(NamedTuple):
    condition: ast.expr
    met: bool


@dataclass(eq=False)
class Scope:
    """A function (or a module's own level) with what the scan needs to know about it."""

    module: Module
    node: Function | None
    owner: str = ""
    parent: Scope | None = None
    calls: list[Made] = field(default_factory=list)
    names: dict[str, ast.expr] = field(default_factory=dict)
    returned: set[str] = field(default_factory=set)
    callers: list[tuple[Scope, Made]] = field(default_factory=list)


@dataclass(eq=False)
class Module:
    place: str
    names: dict[str, ast.expr] = field(default_factory=dict)
    imports: dict[str, tuple[str, str]] = field(default_factory=dict)
    scopes: list[Scope] = field(default_factory=list)
    #: class name -> its attributes set in the class body or on ``self``.
    attributes: dict[str, dict[str, ast.expr]] = field(default_factory=dict)
    bases: dict[str, list[str]] = field(default_factory=dict)
    #: class name -> its declared fields in order, for a table of dataclass rows.
    fields: dict[str, list[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Context:
    """One way a function is reached: its arguments, the name its result gets, and the caller's own context."""

    env: Env
    target: str = ""
    caller: tuple[Scope, Context] | None = None


def last_name(node: ast.AST) -> str:
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def _targets(node: ast.expr) -> str:
    return ast.unparse(node) if isinstance(node, ast.Name | ast.Attribute) else ""


class Reader(ast.NodeVisitor):
    """Fills a :class:`Module` from its tree."""

    def __init__(self, module: Module) -> None:
        self.module = module
        self.scope = Scope(module, None)
        self.owner = ""
        self.loops: tuple[ast.For | ast.comprehension | Test, ...] = ()
        self.label: ast.expr | None = None
        self.made: dict[int, str] = {}
        module.scopes.append(self.scope)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module and not node.level:
            for one in node.names:
                self.module.imports[one.asname or one.name] = (node.module, one.name)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        before, self.owner = self.owner, node.name
        self.module.bases[node.name] = [last_name(base) for base in node.bases]
        self.module.attributes.setdefault(node.name, {})
        self.generic_visit(node)
        self.owner = before

    def _function(self, node: Function) -> None:
        held = (self.scope, self.loops, self.label)
        self.scope = Scope(self.module, node, self.owner, self.scope if self.scope.node else None)
        self.loops, self.label = (), None
        self.module.scopes.append(self.scope)
        self._block(node.body)
        self.scope, self.loops, self.label = held

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function

    def _block(self, body: Iterable[ast.stmt]) -> None:
        """Statements in order. After ``if x: ... return`` the rest only runs when ``x`` is not so."""

        held = self.loops
        for part in body:
            self.visit(part)
            if isinstance(part, ast.If) and not part.orelse:
                if isinstance(part.body[-1], ast.Return | ast.Continue | ast.Raise | ast.Break):
                    self.loops = (*self.loops, Test(part.test, False))
        self.loops = held

    def visit_If(self, node: ast.If) -> None:
        self.visit(node.test)
        held = self.loops
        for body, met in ((node.body, True), (node.orelse, False)):
            self.loops = (*held, Test(node.test, met))
            self._block(body)
        self.loops = held

    def _assign(self, target: ast.expr, value: ast.expr) -> None:
        text = _targets(target)
        if not text:
            return
        self.made[id(value)] = text
        if text.startswith("self.") and text.count(".") == 1:
            known = self.module.attributes.setdefault(self.owner, {})
            if text[5:] not in known or isinstance(known[text[5:]], ast.Constant):
                known[text[5:]] = value
        elif "." not in text:
            if self.scope.node is not None:
                # A name given twice has no one value the scan could know.
                again = text in self.scope.names
                self.scope.names[text] = ast.Name(text) if again else value
            elif self.owner:
                self.module.attributes[self.owner].setdefault(text, value)
            else:
                self.module.names.setdefault(text, value)

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self._assign(target, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if self.owner and self.scope.node is None and isinstance(node.target, ast.Name):
            self.module.fields.setdefault(self.owner, []).append(node.target.id)
        if node.value is not None:
            self._assign(node.target, node.value)
            self.visit(node.value)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self._assign(node.target, node.target)
        self.generic_visit(node)

    def visit_Return(self, node: ast.Return) -> None:
        for one in ast.walk(node):
            if text := _targets(one) if isinstance(one, ast.Name | ast.Attribute) else "":
                self.scope.returned.add(text)
        if isinstance(node.value, ast.Call):
            self.made.setdefault(id(node.value), "return")
            self.scope.returned.add("return")
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self.visit(node.iter)
        held, self.loops = self.loops, (*self.loops, node)
        self._block(node.body)
        self.loops = held
        self._block(node.orelse)

    def _comprehension(self, node: Any) -> None:
        held, self.loops = self.loops, (*self.loops, *node.generators)
        self.generic_visit(node)
        self.loops = held

    visit_ListComp = visit_DictComp = visit_SetComp = visit_GeneratorExp = _comprehension

    def visit_Call(self, node: ast.Call) -> None:
        self.scope.calls.append(Made(node, self.loops, self.made.get(id(node), ""), self.label))
        if last_name(node.func) in ("Label", "LabelFrame", "Labelframe"):
            self.label = next((one.value for one in node.keywords if one.arg == "text"), None)
        self.generic_visit(node)

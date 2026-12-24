"""Finds the settings of the PC screens, and those the PC describes to the phone, by reading the source (HELP-WIKI HW-2).

Nothing is imported or started, so it needs no Tk and no display. A helper that builds a control is followed to each of
its callers, and a loop over a table written in the code to each of its rows, so a new call or row is a new setting. What
cannot be read (a table built while the app runs) counts once. Buttons and tables of results are not settings.
"""

from __future__ import annotations

import ast
import hashlib
import json
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[2]
GUI = ("src/gui", "src/gui_v2")
PHONE_CONTROL = ("src/app/phone_control",)

#: Widget classes a person sets something with; a subclass found in the scanned files counts too.
WIDGETS = frozenset(
    "Entry Combobox Checkbutton Spinbox Scale Radiobutton Listbox OptionMenu Text ScrolledText".split()
)
#: Project widgets that are one control for the user; what they are built of is not counted again.
COMPOSITES = frozenset({"EnhancedSlider", "LabeledSlider"})
MENU_TICKS = {"add_checkbutton": "Checkbutton", "add_radiobutton": "Radiobutton"}
VARIABLES = frozenset({"StringVar", "IntVar", "DoubleVar", "BooleanVar"})
#: Calls that put a help text on widgets, and the place of the id among their arguments.
ATTACH = {"attach_help": 1, "_attach_setting_help": 1, "attach_setting_help": 2}
_RANGES = {"from_": "from", "to": "to", "increment": "step", "resolution": "step", "minimum": "from", "maximum": "to",
           "min_value": "from", "max_value": "to", "step": "step"}  # fmt: skip
_CHOICES = ("values", "choices", "options")
_DEPTH = 5
#: Names that say what a thing is in the code, not which setting it is.
PLAIN_NAMES = frozenset(
    "return self var variable value text widget entry combo combobox spin spinbox check box control field".split()
)


class Control(NamedTuple):
    """One setting: where it is made, its name, what it offers, and whether a help page explains it."""

    place: str
    name: str
    offers: str
    helped: bool

    @property
    def line(self) -> str:
        """How the gap list writes it. The place is not part of it, so moving code changes nothing."""

        return f"{self.name}: {self.offers}" if self.offers else self.name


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


def _compared(how: ast.cmpop, left: Any, right: Any, unknown: Source) -> Any:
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


class _Reader(ast.NodeVisitor):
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


class Scan:
    """The settings of the Python files under ``trees``."""

    def __init__(self, root: Path, trees: Iterable[str], ids: Collection[str]) -> None:
        self.root, self.ids = root, ids
        #: The ids seen beside a control.
        self.used: set[str] = set()
        self._texts: dict[int, str] = {}
        self._contexts: dict[tuple[int, int], list[Context]] = {}
        self.modules: dict[str, Module] = {}
        files = [path for tree in trees for path in sorted((root / tree).rglob("*.py"))]
        self.scanned = [self._read(path.relative_to(root).as_posix()) for path in files]
        self.methods: dict[tuple[str, str], Scope] = {}
        self.classes: dict[str, Module] = {}
        self.named: dict[str, list[Scope]] = {}
        for module in self.scanned:
            for owner in module.bases:
                self.classes.setdefault(owner, module)
            for scope in module.scopes:
                if scope.node is not None and scope.parent is None:
                    self.methods.setdefault((scope.owner or module.place, scope.node.name), scope)
                    self.named.setdefault(scope.node.name, []).append(scope)
        self.widgets = set(WIDGETS)
        for _ in range(3):
            for module in self.scanned:
                self.widgets |= {
                    owner
                    for owner, bases in module.bases.items()
                    if self.widgets & set(bases) and owner not in COMPOSITES
                }
        self._link()

    # --- reading ----------------------------------------------------------------------------------------------

    def _read(self, place: str) -> Module:
        if place not in self.modules:
            module = self.modules[place] = Module(place)
            path = self.root / place
            if path.is_file():
                _Reader(module).visit(ast.parse(path.read_text(encoding="utf-8-sig")))
        return self.modules[place]

    def _imported(self, module: Module, name: str) -> tuple[Module, str] | None:
        found = module.imports.get(name)
        if found is None or not found[0].startswith("src"):
            return None
        place = found[0].replace(".", "/")
        for one in (f"{place}.py", f"{place}/__init__.py"):
            if (self.root / one).is_file():
                return self._read(one), found[1]
        return None

    def _lineage(self, owner: str) -> Iterator[str]:
        waiting, seen = [owner], set()
        while waiting:
            one = waiting.pop(0)
            if one and one not in seen:
                seen.add(one)
                yield one
                if one in self.classes:
                    waiting += self.classes[one].bases[one]

    def _callee(self, scope: Scope, call: ast.Call) -> Scope | None:
        func = call.func
        if isinstance(func, ast.Name):
            here: Scope | None = scope
            while here is not None:
                for one in scope.module.scopes:
                    if one.parent is here and one.node and one.node.name == func.id:
                        return one
                here = here.parent
            found = self.methods.get((scope.module.place, func.id))
            if found is None and (origin := self._imported(scope.module, func.id)):
                found = self.methods.get((origin[0].place, origin[1]))
            return found
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            if func.value.id in ("self", "cls"):
                for owner in self._lineage(scope.owner):
                    if found := self.methods.get((owner, func.attr)):
                        return found
        if isinstance(func, ast.Attribute):
            # ``tab._add_labeled_entry(...)``: a helper of another object, when only one has that name.
            same = self.named.get(func.attr, [])
            return same[0] if len(same) == 1 else None
        return None

    def _link(self) -> None:
        for module in self.scanned:
            for scope in module.scopes:
                for made in scope.calls:
                    found = self._callee(scope, made.call)
                    if found is not None and found is not scope:
                        found.callers.append((scope, made))

    # --- values -----------------------------------------------------------------------------------------------

    def value(self, node: ast.expr, scope: Scope, env: Env, depth: int = 0) -> Any:
        """What an expression is worth, or a :class:`Source` with its text."""

        unknown = Source(ast.unparse(node))
        if depth > 12:
            return unknown

        def again(one: ast.expr) -> Any:
            return self.value(one, scope, env, depth + 1)

        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Tuple | ast.List | ast.Set):
            found: list[Any] = []
            for one in node.elts:
                if isinstance(one, ast.Starred):
                    more = again(one.value)
                    if not isinstance(more, tuple):
                        return unknown
                    found += more
                else:
                    found.append(again(one))
            return tuple(found)
        if isinstance(node, ast.Dict):
            if any(key is None for key in node.keys):
                return unknown
            pairs = [
                (again(key), again(one))
                for key, one in zip(node.keys, node.values, strict=True)
                if key
            ]
            return (
                dict(pairs)
                if all(isinstance(key, str | int | float) for key, _ in pairs)
                else unknown
            )
        if isinstance(node, ast.JoinedStr):
            parts = [
                again(one.value if isinstance(one, ast.FormattedValue) else one)
                for one in node.values
            ]
            return (
                unknown
                if any(isinstance(one, Source) for one in parts)
                else "".join(map(str, parts))
            )
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            inner = again(node.operand)
            return -inner if isinstance(inner, int | float) else unknown
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = again(node.left), again(node.right)
            same = type(left) is type(right) and isinstance(left, tuple | str)
            return left + right if same else unknown
        if isinstance(node, ast.IfExp):
            met = again(node.test)
            return unknown if isinstance(met, Source) else again(node.body if met else node.orelse)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            met = again(node.operand)
            return unknown if isinstance(met, Source) else not met
        if isinstance(node, ast.BoolOp):
            # Enough for a condition: one part may settle it although another cannot be read.
            parts = [again(one) for one in node.values]
            settles = isinstance(node.op, ast.Or)
            if any(not isinstance(one, Source) and bool(one) is settles for one in parts):
                return settles
            return unknown if any(isinstance(one, Source) for one in parts) else not settles
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            return _compared(node.ops[0], again(node.left), again(node.comparators[0]), unknown)
        if isinstance(node, ast.Subscript):
            table, key = again(node.value), again(node.slice)
            try:
                return table[key] if isinstance(table, dict | tuple) else unknown
            except (KeyError, IndexError, TypeError):
                return unknown
        if isinstance(node, ast.Name):
            return self._named(node, scope, env, depth, unknown)
        if isinstance(node, ast.Attribute):
            return self._member(node, scope, env, depth, unknown)
        if isinstance(node, ast.Call):
            return self._called(node, scope, env, depth, unknown)
        return unknown

    def _member(
        self, node: ast.Attribute, scope: Scope, env: Env, depth: int, unknown: Source
    ) -> Any:
        if isinstance(node.value, ast.Name) and isinstance(env.get(node.value.id), Row):
            return env[node.value.id].get(node.attr, unknown)
        owner = last_name(node.value)
        if owner in ("self", "cls") or owner in self.classes:
            start = scope.owner if owner in ("self", "cls") else owner
            for above in self._lineage(start):
                home = self.classes.get(above)
                if home and node.attr in home.attributes[above]:
                    given = home.attributes[above][node.attr]
                    inner = Scope(home, None, above)
                    worth = self.value(given, inner, {}, depth + 1)
                    return unknown if isinstance(worth, Source) else worth
        return unknown

    def _named(self, node: ast.Name, scope: Scope, env: Env, depth: int, unknown: Source) -> Any:
        if node.id in env:
            return env[node.id]
        here: Scope | None = scope
        while here is not None:
            if node.id in here.names:
                if (
                    isinstance(here.names[node.id], ast.Name)
                    and last_name(here.names[node.id]) == node.id
                ):
                    return unknown
                worth = self.value(here.names[node.id], here, env, depth + 1)
                return unknown if isinstance(worth, Source) else worth
            here = here.parent
        if node.id in scope.module.names:
            worth = self.value(
                scope.module.names[node.id], Scope(scope.module, None), {}, depth + 1
            )
            return unknown if isinstance(worth, Source) else worth
        if origin := self._imported(scope.module, node.id):
            home, name = origin
            if name in home.names:
                worth = self.value(home.names[name], Scope(home, None), {}, depth + 1)
                return unknown if isinstance(worth, Source) else worth
        return unknown

    def _called(self, node: ast.Call, scope: Scope, env: Env, depth: int, unknown: Source) -> Any:
        name = last_name(node.func)
        given = [self.value(one, scope, env, depth + 1) for one in node.args]
        if name in ("tuple", "list", "sorted") and len(given) == 1:
            worth = tuple(given[0]) if isinstance(given[0], tuple | dict) else unknown
            return (
                tuple(sorted(worth, key=str))
                if name == "sorted" and isinstance(worth, tuple)
                else worth
            )
        if name == "zip" and given and all(isinstance(one, tuple) for one in given):
            return tuple(zip(*given, strict=False))
        if name == "enumerate" and given and isinstance(given[0], tuple):
            return tuple(enumerate(given[0]))
        if isinstance(node.func, ast.Attribute) and name in ("items", "keys", "values", "get"):
            table = self.value(node.func.value, scope, env, depth + 1)
            if not isinstance(table, dict):
                return unknown
            if name == "get":
                known = given and not isinstance(given[0], Source)
                return (
                    table.get(given[0], given[1] if len(given) > 1 else None) if known else unknown
                )
            return tuple(getattr(table, name)())
        if isinstance(node.func, ast.Name) and (row := self._row(node, given, scope, env, depth)):
            return row
        callee = self._callee(scope, node)
        if callee and callee.node and isinstance(callee.node.body[-1], ast.Return):
            answer = callee.node.body[-1].value
            if answer is not None and len(callee.node.body) <= 2:
                inner = self._arguments(callee, node, scope, env)
                worth = self.value(answer, callee, inner, depth + 1)
                return unknown if isinstance(worth, Source) else worth
        return unknown

    def _row(
        self, node: ast.Call, given: list[Any], scope: Scope, env: Env, depth: int
    ) -> Row | None:
        """A dataclass row written in a table, by its fields."""

        home, name = scope.module, last_name(node.func)
        if name not in home.fields:
            origin = self._imported(home, name)
            if origin is None or origin[1] not in origin[0].fields:
                return None
            home, name = origin
        found = Row(
            {
                key: self.value(home.attributes[name][key], Scope(home, None, name), {}, depth + 1)
                for key in home.fields[name]
                if key in home.attributes[name]
            }
        )
        found.update(zip(home.fields[name], given, strict=False))
        found.update(
            {
                word.arg: self.value(word.value, scope, env, depth + 1)
                for word in node.keywords
                if word.arg
            }
        )
        return found

    # --- contexts ---------------------------------------------------------------------------------------------

    def _arguments(self, callee: Scope, call: ast.Call, scope: Scope, env: Env) -> dict[str, Any]:
        assert callee.node is not None
        spec = callee.node.args
        names = [one.arg for one in (*spec.posonlyargs, *spec.args)]
        found: dict[str, Any] = {}
        for name, default in zip(
            names[len(names) - len(spec.defaults) :], spec.defaults, strict=True
        ):
            found[name] = self.value(default, callee, {})
        for one, given in zip(spec.kwonlyargs, spec.kw_defaults, strict=True):
            if given is not None:
                found[one.arg] = self.value(given, callee, {})
        if names[:1] in (["self"], ["cls"]):
            names = names[1:]
        for name, given in zip(names, call.args, strict=False):
            if isinstance(given, ast.Starred):
                break
            found[name] = self.value(given, scope, env)
        for word in call.keywords:
            if word.arg:
                found[word.arg] = self.value(word.value, scope, env)
        return found

    def _rows(self, loops: Iterable[Any], scope: Scope, env: Env) -> list[Env]:
        """The environments inside these loops: one per row of a table that can be read, without those a condition
        on the way rules out."""

        found: list[Env] = [dict(env)]
        for loop in loops:
            if isinstance(loop, Test):
                found = [
                    one
                    for one in found
                    if isinstance(met := self.value(loop.condition, scope, one), Source)
                    or bool(met) is loop.met
                ]
                continue
            after: list[Env] = []
            for one in found:
                table = self.value(loop.iter, scope, one)
                rows = tuple(table) if isinstance(table, tuple | dict) else None
                for row in rows if rows else (None,):
                    after.append({**one, **self._bound(loop.target, row, known=bool(rows))})
            found = after
        return found

    def _bound(self, target: ast.expr, row: Any, *, known: bool) -> dict[str, Any]:
        if isinstance(target, ast.Name):
            return {target.id: row if known else Source(target.id)}
        found: dict[str, Any] = {}
        if isinstance(target, ast.Tuple | ast.List):
            fits = known and isinstance(row, tuple) and len(row) == len(target.elts)
            for place, one in enumerate(target.elts):
                found |= self._bound(one, row[place] if fits else None, known=fits)
        return found

    def contexts(self, scope: Scope, depth: int = 0) -> list[Context]:
        key = (id(scope), depth)
        if key not in self._contexts:
            self._contexts[key] = self._reached(scope, depth)
        return self._contexts[key]

    def _reached(self, scope: Scope, depth: int) -> list[Context]:
        outer = self.contexts(scope.parent, depth + 1) if scope.parent and depth < _DEPTH else None
        found: list[Context] = []
        if depth < _DEPTH:
            for caller, (call, loops, target, _label) in scope.callers:
                for above in self.contexts(caller, depth + 1):
                    for env in self._rows(loops, caller, above.env):
                        given = self._arguments(scope, call, caller, env)
                        found.append(
                            Context(
                                given, target, (caller, Context(env, above.target, above.caller))
                            )
                        )
        found = found or [Context({})]
        if outer:
            found = [
                Context({**up.env, **one.env}, one.target, one.caller or up.caller)
                for up in outer
                for one in found
            ]
        unique = {repr((sorted(one.env.items(), key=lambda pair: pair[0]), one.target,
                        id(one.caller[0]) if one.caller else 0)): one for one in found}  # fmt: skip
        return list(unique.values())

    # --- controls ---------------------------------------------------------------------------------------------

    def _text(self, node: ast.AST) -> str:
        """The code of a node of a scanned file, worked out once."""

        if id(node) not in self._texts:
            self._texts[id(node)] = ast.unparse(node)
        return self._texts[id(node)]

    def _explains(self, node: ast.expr, scope: Scope, env: Env) -> bool:
        worth = self.value(node, scope, env)
        known = isinstance(worth, str) and worth in self.ids
        if known:
            self.used.add(worth)
        return known

    def _helped(self, scope: Scope, context: Context, targets: set[str], env: Env) -> bool:
        """Whether an attach call here, or where the made widget is handed back to, names a page for it."""

        for call, _loops, _target, _label in scope.calls:
            place = ATTACH.get(last_name(call.func))
            if place is None or len(call.args) <= place:
                continue
            on = (
                [call.args[0]]
                if place == 1 and last_name(call.func) == "attach_help"
                else call.args[place + 1 :]
            )
            words = {self._text(one) for one in on}
            words |= {self._text(word.value) for word in call.keywords}
            if words & targets and self._explains(call.args[place], scope, env):
                return True
        if context.caller and context.target and targets & scope.returned:
            above, up = context.caller
            return self._helped(above, up, {context.target}, up.env)
        # ``self._sampler_combo`` made in one method and explained in another.
        own = {one for one in targets if one.startswith("self.")}
        if own:
            for owner in self._lineage(scope.owner):
                for other in self.classes[owner].scopes if owner in self.classes else ():
                    if (
                        other is not scope
                        and other.owner == owner
                        and self._attached(other, own, {})
                    ):
                        return True
        # A widget handed to a helper that labels it: ``self._row("Preset", "preset", combo)``.
        for call, loops, _target, _label in scope.calls:
            given = [*call.args, *(word.value for word in call.keywords)]
            if not any(self._text(one) in targets for one in given):
                continue
            callee = self._callee(scope, call)
            if callee is None or callee is scope or callee.node is None:
                continue
            for row in self._rows(loops, scope, env):
                inner = self._arguments(callee, call, scope, row)
                handed = {
                    name
                    for name, one in inner.items()
                    if isinstance(one, Source) and one.text in targets
                }
                if handed and self._attached(callee, handed, inner):
                    return True
        return False

    def _attached(self, scope: Scope, targets: set[str], env: Env) -> bool:
        for call, _loops, _target, _label in scope.calls:
            place = ATTACH.get(last_name(call.func))
            if place is None or len(call.args) <= place:
                continue
            if {self._text(one) for one in call.args} & targets:
                if self._explains(call.args[place], scope, env):
                    return True
        return False

    def _default(self, variable: ast.expr, scope: Scope, context: Context, env: Env) -> Any:
        """The value the control's variable starts with, where the code says it."""

        given = env.get(variable.id) if isinstance(variable, ast.Name) else None
        if isinstance(given, Source) and context.caller:
            above, up = context.caller
            node = ast.parse(given.text, mode="eval").body
            return self._default(node, above, up, up.env)
        made: ast.expr | None = None
        home = scope
        if isinstance(variable, ast.Name):
            here: Scope | None = scope
            while here is not None and made is None:
                made, here = here.names.get(variable.id), here.parent
            if made is None or isinstance(made, ast.Name):
                return Source("")
        elif isinstance(variable, ast.Attribute) and last_name(variable.value) == "self":
            for owner in self._lineage(scope.owner):
                module = self.classes.get(owner)
                if module and variable.attr in module.attributes[owner]:
                    made, home = module.attributes[owner][variable.attr], Scope(module, None, owner)
                    break
        if isinstance(made, ast.Call) and last_name(made.func) in VARIABLES:
            start = [word.value for word in made.keywords if word.arg == "value"] or made.args[1:2]
            if start:
                return self.value(start[0], home, env if home is scope else {})
        return Source("")

    def _control(self, kind: str, made: Made, scope: Scope, context: Context, env: Env) -> Control:
        call, target = made.call, made.target
        words = {word.arg: word.value for word in call.keywords if word.arg}
        variable = next((words[one] for one in ("textvariable", "variable", "listvariable") if one in words), None)  # fmt: skip
        name = ""
        if variable is not None:
            worth = self.value(variable, scope, env)
            name = worth.name if isinstance(worth, Source) else ""
        if not name and target in scope.returned and context.target:
            name = context.target.rsplit(".", 1)[-1]
        if not name and target != "return":
            name = target.rsplit(".", 1)[-1]
        if name in env or not name.isidentifier() or name in PLAIN_NAMES:
            # The code gives it no name of its own: its words, the argument it was made with, or the label before it.
            said = [self.value(words[one], scope, env) for one in ("text", "label") if one in words]
            said += [
                env[key]
                for key in ("help_key", "key", "label", "text", "title", "name", "field")
                if key in env
            ]
            said += [one for one in env.values() if isinstance(one, str)]
            said += [self.value(made.label, scope, env)] if made.label is not None else []
            text = next((one for one in said if isinstance(one, str) and one.strip()), "")
            name = (
                text[:60]
                or (name if name != "return" else "")
                or (scope.node.name if scope.node else "")
            )
        offers: dict[str, Any] = {}
        for key, node in words.items():
            if key in _RANGES:
                offers[_RANGES[key]] = self.value(node, scope, env)
            elif key in _CHOICES or (kind == "Radiobutton" and key == "value"):
                offers["choices"] = self.value(node, scope, env)
            elif key == "default":
                offers["default"] = self.value(node, scope, env)
        if variable is not None:
            offers["default"] = self._default(variable, scope, context, env)
        helped = bool(target) and self._helped(scope, context, {target}, env)
        return Control(scope.module.place, f"{kind} {name}", offer_line(offers), helped)

    def _kinds(self, call: ast.Call, scope: Scope) -> str:
        name = last_name(call.func)
        if name in self.widgets | COMPOSITES:
            return name
        if name in MENU_TICKS:
            return MENU_TICKS[name]
        # ``made = ttk.Combobox if choices else ttk.Entry`` and then ``made(...)``.
        chosen = scope.names.get(name) if isinstance(call.func, ast.Name) else call.func
        if (
            isinstance(chosen, ast.IfExp | ast.Subscript)
            or chosen is not call.func
            and chosen is not None
        ):
            if isinstance(chosen, ast.Call):
                return ""
            for one in ast.walk(chosen):
                if last_name(one) in self.widgets:
                    return last_name(one)
        return ""

    def controls(self) -> list[Control]:
        found: list[Control] = []
        for module in self.scanned:
            grouped: dict[str, list[Control]] = {}
            for scope in module.scopes:
                if scope.owner in COMPOSITES:
                    continue
                sites = [
                    (made, kind) for made in scope.calls if (kind := self._kinds(made.call, scope))
                ]
                if not sites:
                    continue
                contexts = self.contexts(scope)
                for made, kind in sites:
                    unique: dict[str, Control] = {}
                    ways = [
                        (context, env)
                        for context in contexts
                        for env in self._rows(made.around, scope, context.env)
                    ]
                    # Never lose a control: conditions that rule out every way were read wrongly.
                    for context, env in ways or [(one, one.env) for one in contexts]:
                        one = self._control(kind, made, scope, context, env)
                        held = unique.get(one.line)
                        if held is None or held.helped and not one.helped:
                            unique[one.line] = one
                    for one in unique.values():
                        if kind == "Radiobutton":
                            grouped.setdefault(one.name, []).append(one)
                        else:
                            found.append(one)
            found += [_one_choice(rows) for rows in grouped.values()]
        return sorted(found)

    def described(self) -> list[tuple[str, str]]:
        """``(place, line)`` of the settings the PC describes to the phone: ``entry("steps", "Steps", ...)``."""

        found = []
        for module in self.scanned:
            for scope in module.scopes:
                for call, loops, _target, _label in scope.calls:
                    if last_name(call.func) != "entry" or not self._describes(module):
                        continue
                    for context in self.contexts(scope):
                        for env in self._rows(loops, scope, context.env):
                            words = {word.arg: word.value for word in call.keywords if word.arg}
                            offers = {
                                _RANGES.get(key, key): self.value(words[key], scope, env)
                                for key in ("minimum", "maximum", "step", "choices", "default")
                                if key in words
                            }
                            key = self.value(call.args[0], scope, env) if call.args else Source("")
                            text = key.name if isinstance(key, Source) else str(key)
                            found.append(
                                (module.place, f"{text}: {offer_line(offers)}".removesuffix(": "))
                            )
        return sorted(set(found))

    def _describes(self, module: Module) -> bool:
        return module.place.endswith("/descriptors.py") or module.imports.get("entry", ("",))[0].endswith(".descriptors")  # fmt: skip


def _one_choice(rows: list[Control]) -> Control:
    """The radio buttons of one variable are one setting."""

    choices = sorted({one.offers for one in rows})
    parts = [row.split("; ") for row in choices]
    values = sorted({part for row in parts for part in row if part.startswith("choices ")})
    rest = sorted(
        {part for row in parts for part in row if part and not part.startswith("choices ")}
    )
    said = [f"choices {', '.join(one[8:] for one in values)}"] if values else []
    return rows[0]._replace(
        offers="; ".join([*said, *rest]), helped=any(one.helped for one in rows)
    )


def _plain(worth: Any) -> Any:
    """A value for the list; ``None`` for one the scan cannot read, which is then not compared."""

    if isinstance(worth, Source):
        return None
    if isinstance(worth, tuple):
        rows = [_plain(one) for one in worth]
        return None if any(one is None for one in rows) else rows
    if isinstance(worth, dict):
        return _plain(worth["id"] if "id" in worth else tuple(worth))
    return worth if isinstance(worth, str | int | float | bool) else None


def offer_line(offers: Mapping[str, Any]) -> str:
    """The range, step, choices and default in one short text, as far as the code says them."""

    said = []
    for key in ("from", "to", "step", "choices", "default"):
        worth = _plain(offers.get(key))
        if worth is None or worth == "" or worth == []:
            continue
        if key != "choices":
            text = json.dumps(worth, ensure_ascii=False)
        elif isinstance(worth, list):
            text = ", ".join(
                " = ".join(map(str, one)) if isinstance(one, list) else str(one) for one in worth
            )
        else:
            text = str(worth)
        text = " ".join(text.split())
        if len(text) > 70:
            count = f"{len(worth)} " if isinstance(worth, list) else ""
            text = f"{count}[{hashlib.sha256(text.encode()).hexdigest()[:8]}]"
        said.append(f"{key} {text}")
    return "; ".join(said)

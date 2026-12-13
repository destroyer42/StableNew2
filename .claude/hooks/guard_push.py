"""PreToolUse guard for Bash and PowerShell: no push whose target is main, wherever it is run from.

The deny rules in ``.claude/settings.json`` match command text only, so they cannot see which branch is checked out
(``git push`` or ``git push origin HEAD`` on main) and they miss global options in front of the subcommand
(``git -c key=value push --force``). This guard reads the command, finds every ``git push`` in it, and asks git in
that command's directory what the push would change. It refuses a push that

- targets main: named in a refspec, or implied by the checked-out branch, by ``push.default`` or by the branch's
  upstream;
- forces, deletes, prunes or mirrors (``--force``, ``-f``, ``+ref``, ``--delete``, ``:ref``, ``--all`` too);
- cannot be judged: a variable as the target, a detached HEAD or an unknown directory where the branch decides,
  or configured ``remote.<name>.push`` refspecs.

Pushing a named branch, or HEAD from a branch that is not main, passes, as does every command without a push.

``evaluate()`` is the whole decision, so tests call it in-process. As a hook, exit code 2 blocks the call and shows
stderr to Claude. It fails closed for push commands only: unreadable input, a parse error or a git call that fails
blocks a command that mentions a push (``.claude/settings.json`` covers a missing interpreter the same way).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True

SHELL_TOOLS = {"bash", "powershell"}
SEPARATORS = {";", "&", "|", "\n", "(", ")", "{", "}"}
# Words that may stand in front of a command without changing which command runs.
PREFIXES = {
    "env",
    "command",
    "exec",
    "sudo",
    "time",
    "nohup",
    "winpty",
    "then",
    "do",
    "else",
    "elif",
    "if",
    "while",
    "!",
}
NESTED_SHELLS = {
    "bash",
    "sh",
    "zsh",
    "pwsh",
    "powershell",
    "cmd",
    "eval",
    "iex",
    "invoke-expression",
}
CHANGE_DIRECTORY = {"cd", "chdir", "sl", "set-location", "pushd", "push-location"}
GLOBALS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
PUSH_OPTIONS_WITH_VALUE = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
UNKNOWN = re.compile(r"[$`%]")
ASSIGNMENT = re.compile(r"^(\$env:)?[A-Za-z_]\w*\+?=", re.I)
MAIN = "main"


class Refused(Exception):
    """The reason a push must not run."""


# -- reading the command ------------------------------------------------------------------------------------------


def _closing(text: str, start: int, opener: str, closer: str) -> int:
    """The index of the ``closer`` that ends the group opened just before ``start``."""
    depth = 1
    quote = ""
    for index in range(start, len(text)):
        char = text[index]
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if not depth:
                return index
    raise Refused("the command has an unclosed bracket")


def _quoted(text: str, start: int, powershell: bool) -> tuple[str, int]:
    """The content of the quoted string that opens at ``start`` and the index after it."""
    quote = text[start]
    escape = "" if quote == "'" else "`" if powershell else "\\"
    out: list[str] = []
    index = start + 1
    while index < len(text):
        char = text[index]
        if escape and char == escape and index + 1 < len(text) and text[index + 1] in '"\\`$':
            out.append(text[index + 1])
            index += 2
            continue
        if char == quote:
            return "".join(out), index + 1
        out.append(char)
        index += 1
    raise Refused("the command has an unclosed quote")


class _Reader:
    """Splits a Bash or PowerShell command into words and separators; keeps ``$(...)`` bodies for a second look."""

    def __init__(self, text: str, powershell: bool) -> None:
        self.text = text
        self.powershell = powershell
        self.tokens: list[tuple[bool, str]] = []  # (is separator, value)
        self.nested: list[str] = []
        self.word: list[str] | None = None
        self.heredocs: list[str] = []
        self.index = 0

    def add(self, value: str) -> None:
        self.word = [*(self.word or []), value]

    def end_word(self) -> None:
        if self.word is not None:
            self.tokens.append((False, "".join(self.word)))
            self.word = None

    def separator(self, char: str) -> None:
        self.end_word()
        self.tokens.append((True, char))
        self.index += 1
        if char == "\n":
            self.skip_heredocs()

    def skip_heredocs(self) -> None:
        while self.heredocs:
            end = re.compile(rf"^[ \t]*{re.escape(self.heredocs.pop(0))}[ \t]*$", re.M).search(
                self.text, self.index
            )
            self.index = len(self.text) if end is None else end.end()

    def read(self) -> None:
        while self.index < len(self.text):
            self.step()
        self.end_word()

    def step(self) -> None:
        text, index = self.text, self.index
        char, rest = text[index], text[index : index + 3]
        escape = "`" if self.powershell else "\\"
        if char == escape and index + 1 < len(text):
            following = text[index + 1]
            if following != "\n":  # an escaped newline joins two lines
                # A backslash in an unquoted Windows path is kept; the shell would drop it, git never sees main in it.
                self.add(following if following in " \"'\\$;&|()`#" else char + following)
            self.index += 2
        elif self.powershell and rest[:2] in ("@'", '@"'):
            self.here_string(rest[1])
        elif char in "\"'":
            value, self.index = _quoted(text, index, self.powershell)
            self.add(value)
            if char == '"':
                self.substitutions(value)
        elif rest[:2] == "$(":
            end = _closing(text, index + 2, "(", ")")
            self.nested.append(text[index + 2 : end])
            self.add(text[index : end + 1])
            self.index = end + 1
        elif char == "#" and self.word is None:
            end = text.find("\n", index)
            self.index = len(text) if end < 0 else end
        elif not self.powershell and rest[:2] == "<<" and rest != "<<<":
            self.heredoc_marker()
        elif char == "&" and (rest[:2] == "&>" or (index and text[index - 1] in "<>")):
            self.add(char)  # a redirection such as 2>&1
            self.index += 1
        elif char in SEPARATORS:
            self.separator(char)
        elif char.isspace():
            self.end_word()
            self.index += 1
        else:
            self.add(char)
            self.index += 1

    def here_string(self, quote: str) -> None:
        end = self.text.find(f"\n{quote}@", self.index + 2)
        if end < 0:
            raise Refused("the command has an unclosed here-string")
        value = self.text[self.index + 2 : end]
        self.add(value)
        if quote == '"':
            self.substitutions(value)
        self.index = end + 3

    def heredoc_marker(self) -> None:
        found = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_][\w-]*)\1").match(self.text, self.index)
        if found:
            self.heredocs.append(found.group(2))
        self.index = found.end() if found else self.index + 2

    def substitutions(self, value: str) -> None:
        for found in re.finditer(r"\$\(", value):
            try:
                end = _closing(value, found.end(), "(", ")")
            except Refused:
                continue
            self.nested.append(value[found.end() : end])


# -- asking git ---------------------------------------------------------------------------------------------------


def _local_path(path: str) -> str:
    """A shell's spelling of a directory as this Python can open it."""
    path = os.path.expanduser(path)
    drive = re.match(r"^/([A-Za-z])(/|$)", path)
    if drive and os.name == "nt":
        path = f"{drive.group(1)}:/{path[drive.end() :]}"
    return path


def _join(base: str | None, path: str) -> str | None:
    """``path`` seen from ``base``; None when it cannot be known."""
    if UNKNOWN.search(path) or path == "-":
        return None
    path = _local_path(path)
    if os.path.isabs(path):
        return os.path.normpath(path)
    return None if base is None else os.path.normpath(os.path.join(base, path))


class _Repo:
    """Read-only git queries in the directory, and with the global options, of one command."""

    def __init__(self, cwd: str | None, options: list[str]) -> None:
        self.cwd = cwd if cwd and os.path.isdir(cwd) else None
        self.options = options

    def git(self, *args: str) -> str | None:
        """The command's output, or None when git answers "no" (exit 1)."""
        if self.cwd is None:
            raise Refused(
                "the directory it runs in is not known here; run the push as its own command"
            )
        result = subprocess.run(
            ["git", *self.options, *args],
            cwd=self.cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if result.returncode not in (0, 1):
            raise Refused(f"git could not be asked about {self.cwd}: {result.stderr.strip()[:200]}")
        return result.stdout.strip() if result.returncode == 0 else None

    def branch(self) -> str:
        name = self.git("symbolic-ref", "--quiet", "--short", "HEAD")
        if not name:
            raise Refused("HEAD is detached; name the branch to push to (HEAD:claude/name)")
        return name

    def config(self, key: str) -> str | None:
        return self.git("config", "--get", key)


# -- judging a push -----------------------------------------------------------------------------------------------


def _is_main(ref: str) -> bool:
    return ref.removeprefix("refs/").removeprefix("heads/") == MAIN


def _check_name(branch: str, repo: _Repo, state: dict) -> None:
    """A push of ``branch`` with no destination written: git picks one from the name and the configuration."""
    if _is_main(branch):
        raise Refused("it pushes main")
    if repo.cwd is None:
        return  # a named branch goes to the same name unless configuration says otherwise
    if (repo.config("push.default") or "") in ("upstream", "tracking"):
        if _is_main(repo.config(f"branch.{branch.removeprefix('refs/heads/')}.merge") or ""):
            raise Refused(f"push.default sends {branch} to its upstream, which is main")


def _check_refspec(refspec: str, repo: _Repo, state: dict) -> None:
    if refspec.startswith("+"):
        raise Refused("a +refspec forces the push")
    if UNKNOWN.search(refspec) or "*" in refspec:
        raise Refused(f"the target {refspec!r} is not written out; name the branch")
    source, colon, target = refspec.partition(":")
    if colon:
        if not source:
            raise Refused(
                "it deletes a remote branch"
                if target
                else "':' pushes every matching branch, main included"
            )
        if not target or target in ("HEAD", "@") or _is_main(target):
            raise Refused(f"its target {target or '(none)'!r} is main, or may be")
        return
    if source in ("HEAD", "@"):
        source = state.get("branch") or repo.branch()
    _check_name(source, repo, state)


def _check_implied(remote: str | None, repo: _Repo, state: dict) -> None:
    """A push with no refspec."""
    branch = state.get("branch") or repo.branch()
    if _is_main(branch):
        raise Refused("main is checked out and no other target is named")
    remote = remote or (
        repo.config(f"branch.{branch}.pushRemote")
        or repo.config("remote.pushDefault")
        or repo.config(f"branch.{branch}.remote")
        or "origin"
    )
    if (
        repo.git("config", "--get-all", f"remote.{remote}.push")
        or repo.config(f"remote.{remote}.mirror") == "true"
    ):
        raise Refused(f"remote.{remote} has its own push settings; name the branch")
    default = repo.config("push.default") or "simple"
    if default == "matching":
        raise Refused("push.default=matching pushes main too; name the branch")
    if default in ("upstream", "tracking") and _is_main(
        repo.config(f"branch.{branch}.merge") or ""
    ):
        raise Refused(f"push.default sends {branch} to its upstream, which is main")


def _split_push(arguments: list[str]) -> tuple[list[str], list[str]]:
    """The long option names and short letters given, and the positional words."""
    options: list[str] = []
    words: list[str] = []
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        index += 1
        if re.match(r"^\d*[<>]", argument):  # a redirection and, when it stands alone, its file
            index += 1 if argument.rstrip("<>&").isdigit() or argument.strip("<>") == "" else 0
        elif argument == "--":
            words += arguments[index:]
            break
        elif argument.startswith("--"):
            options.append(argument.partition("=")[0])
            index += argument in PUSH_OPTIONS_WITH_VALUE
        elif argument.startswith("-") and len(argument) > 1:
            letters = argument[1:].partition("o")
            options += [f"-{letter}" for letter in letters[0] + letters[1]]
            index += bool(letters[1]) and not letters[2]
        else:
            words.append(argument)
    return options, words


def _forbidden_option(option: str) -> bool:
    # git accepts any unambiguous start of a long option, so --forc and --del count too.
    if option in ("-f", "-d"):
        return True
    if not option.startswith("--") or len(option) < 4:
        return False
    if any(
        name.startswith(option)
        for name in ("--delete", "--mirror", "--prune", "--all", "--branches", "--force")
    ):
        return True
    return option == "--force-with-lease"


def check_push(arguments: list[str], repo: _Repo, state: dict) -> None:
    """Raise ``Refused`` when ``git push <arguments>`` could change main or rewrite or delete remote refs."""
    options, words = _split_push(arguments)
    for option in options:
        if _forbidden_option(option):
            raise Refused(f"{option} forces, deletes or pushes every branch")
    remote, refspecs = (words[0], words[1:]) if words else (None, [])
    if not refspecs:
        if "--tags" not in options:
            _check_implied(remote, repo, state)
        return
    index = 0
    while index < len(refspecs):
        if refspecs[index] == "tag" and index + 1 < len(refspecs):
            index += 2
            continue
        _check_refspec(refspecs[index], repo, state)
        index += 1


# -- walking the command ------------------------------------------------------------------------------------------


def _name(word: str) -> str:
    return re.split(r"[\\/]", word)[-1].lower().removesuffix(".exe")


def _command(words: list[str]) -> list[str]:
    """The command and its arguments, past assignments and wrappers."""
    index = 0
    while index < len(words):
        word = words[index]
        if ASSIGNMENT.match(word) or word.lower() in PREFIXES or word == ".":
            index += 1
        elif word.lower() == "timeout":
            index += 2
        else:
            break
    return words[index:]


def _git_call(words: list[str], state: dict) -> None:
    """One ``git ...`` invocation: check it if it is a push, remember it if it changes the branch."""
    cwd = state["cwd"]
    options: list[str] = []
    index = 0
    while index < len(words) and words[index].startswith("-"):
        option = words[index]
        value = (
            words[index + 1] if option in GLOBALS_WITH_VALUE and index + 1 < len(words) else None
        )
        if option == "-C" and value is not None:
            cwd = _join(cwd, value)
        elif value is not None:
            options += [option, value]
        elif option.startswith(("--git-dir=", "--work-tree=")):
            options.append(option)
        index += 1 if value is None else 2
    if index >= len(words):
        return
    subcommand, arguments = words[index], words[index + 1 :]
    if subcommand == "push":
        check_push(arguments, _Repo(cwd, options), state)
    elif subcommand in ("switch", "checkout"):
        _follow_checkout(subcommand, arguments, _Repo(cwd, options), state)


def _follow_checkout(subcommand: str, arguments: list[str], repo: _Repo, state: dict) -> None:
    """The branch a later push in the same command will find checked out."""
    for index, argument in enumerate(arguments[:-1]):
        if argument in ("-b", "-B", "-c", "-C", "--create", "--orphan"):
            state["branch"] = arguments[index + 1]
            return
    words = [argument for argument in arguments if not argument.startswith("-")]
    if len(words) != 1 or "--" in arguments:
        return
    name = words[0]
    if _is_main(name) or subcommand == "switch":
        state["branch"] = name
    elif repo.cwd and repo.git("rev-parse", "--verify", "--quiet", f"refs/heads/{name}"):
        state["branch"] = name


def _simple_command(words: list[str], state: dict, powershell: bool) -> None:
    words = _command(words)
    if not words:
        return
    name = _name(words[0])
    if name == "git":
        _git_call(words[1:], state)
    elif name in CHANGE_DIRECTORY:
        targets = [
            word for word in words[1:] if word.lower() not in ("-path", "-literalpath", "--", "/d")
        ]
        state["cwd"] = _join(state["cwd"], targets[0] if targets else "~")
        state.pop("branch", None)
    elif name == "popd" or name == "pop-location":
        state["cwd"] = None
    elif name in NESTED_SHELLS:
        for argument in words[1:]:
            if "push" in argument:
                inner = (
                    powershell
                    if name == "eval"
                    else name in ("pwsh", "powershell", "iex", "invoke-expression")
                )
                _scan(argument, dict(state), inner)


def _scan(text: str, state: dict, powershell: bool) -> None:
    reader = _Reader(text.replace("\r\n", "\n"), powershell)
    reader.read()
    words: list[str] = []
    scopes: list[dict] = []
    for is_separator, value in [*reader.tokens, (True, "\n")]:
        if not is_separator:
            words.append(value)
            continue
        _simple_command(words, state, powershell)
        words = []
        if value == "(":  # a subshell's cd ends with it
            scopes.append(dict(state))
        elif value == ")" and scopes:
            state.clear()
            state.update(scopes.pop())
    for body in reader.nested:
        _scan(body, dict(state), powershell)


def _mentions_push(command: str) -> bool:
    return "push" in command and "git" in command.lower()


def evaluate(tool_name: str, tool_input: dict, cwd: str) -> str | None:
    """The reason this call must be blocked, or None to let it run."""
    if tool_name.lower() not in SHELL_TOOLS:
        return None
    command = str(tool_input.get("command") or "")
    if not _mentions_push(command):
        return None
    try:
        _scan(
            command, {"cwd": _local_path(cwd) if cwd else None}, tool_name.lower() == "powershell"
        )
    except Refused as refused:
        return (
            f"Blocked: this git push is not allowed: {refused}. Push a named feature branch "
            "(git push -u origin claude/name); main changes only through a pull request (AGENTS.md section 5)."
        )
    return None


def main() -> int:
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        data = json.loads(raw)
        tool_name, tool_input = data["tool_name"], data["tool_input"]
        if not isinstance(tool_input, dict):
            raise ValueError("tool_input is not an object")
        reason = evaluate(str(tool_name), tool_input, str(data.get("cwd") or ""))
    except Exception as exc:  # noqa: BLE001 - fail closed, but only for something that looks like a push
        if "push" not in raw:
            return 0
        reason = f"Blocked: guard_push could not check this command ({type(exc).__name__}: {exc})."
    if reason is None:
        return 0
    print(reason, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

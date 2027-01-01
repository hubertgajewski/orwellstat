#!/usr/bin/env python3
"""Shared Claude/Codex hook for direct git push commands.

A direct `git push` runs the checks. Any other push is blocked, and so is an unknown Git subcommand, which could
be an alias for push. Everything else is ignored.

This is a text check against pushing by accident, not a defence against deliberate evasion.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Literal


Decision = Literal["none", "block", "allow"]

BLOCK_MESSAGES = {
    "claude": 'BLOCKED: use a direct git push command so the /deep-review agent hook runs before publication (avoid wrappers like "cd repo && git push").',
    "codex": 'BLOCKED: use a direct git push command so verification runs before publication (avoid wrappers like "cd repo && git push").',
}

# Any other subcommand could be an alias for push. Git ignores aliases that reuse these names.
KNOWN_SUBCOMMANDS = set(
    """
    add apply blame branch cat-file checkout cherry-pick check-ignore check-ref-format clean clone commit
    commit-graph config describe diff diff-index diff-tree fetch for-each-ref fsck gc grep help init log ls-files
    ls-remote ls-tree merge merge-base mv name-rev pull range-diff reflog rebase remote reset restore rev-list
    rev-parse rm shortlog show show-ref stash status submodule switch symbolic-ref tag version worktree
    """.split()
)

# A `$(...)` counts as one word even though it contains spaces.
WORD = r"(?:[^\s$]*\$\([^)]*\)\S*|\S+)"
OPTION_WITH_VALUE = r"(?:-[Cc]|--git-dir|--work-tree|--namespace|--exec-path|--config-env)\s"
GIT = rf"\bgit(?:\s(?:{OPTION_WITH_VALUE}{WORD}|(?!{OPTION_WITH_VALUE})-{WORD}))*"
DIRECT_PUSH_RE = re.compile(r"git\s+push(?:\s[^;&|<>`]*)?")
PUSH_RE = re.compile(rf"{GIT}\s(?:push|send-pack)\b|\bgit-send-pack\b")
# Git where a command starts: after shell syntax, or after a word that runs another command.
GIT_COMMAND_RE = re.compile(
    r"(?:^|[;&|(){`]|\b(?:if|then|else|do|while|until|time|exec|command(?!\s-\w*[vV])|env|eval|xargs"
    r"|(?:ba|da|z)?sh(?=\s-\w*c))\b[^;&|]*?\s)"
    rf"\s?(?:\w+=\S*\s)*(?:/\S*/)?{GIT}\s(?!-)([^\s;&|)`<>]+)"
)
# `xargs git` takes its subcommand from the input.
XARGS_GIT_RE = re.compile(rf"\bxargs\b[^;&|]*{GIT}\s?(?:$|[;&|<])")
# These run quoted text as code, so their quoted text counts too.
RUNS_QUOTED_TEXT_RE = re.compile(
    r"(?<!\.)\b(?:bash|dash|sh|zsh|eval|env|xargs|python3?|node|ssh|foreach)\b|\brebase\s.*(?:-\w*x|--exec)|\$\(|`"
)
QUOTED_RE = re.compile(r"'[^']*'" r'|"(?:\\.|[^"\\])*"')


def drop_quoted_data(match: re.Match[str]) -> str:
    """Drop quoted text with spaces, such as a commit message, unless it contains a substitution that runs."""
    quoted = match[0]
    runs = quoted[0] == '"' and ("$(" in quoted or "`" in quoted)
    return "_" if " " in quoted and not runs else quoted


def command_decision(command: str) -> Decision:
    # Join continued lines, and let every other newline end a command.
    command = command.strip().replace("\\\n", " ").replace("\n", " ; ")
    if DIRECT_PUSH_RE.fullmatch(command) and "$(" not in command:
        return "allow"
    without_data = QUOTED_RE.sub(drop_quoted_data, command)
    text = command if RUNS_QUOTED_TEXT_RE.search(without_data) else without_data
    text = " ".join(re.sub(r"""["'\\]""", "", text).split())
    if PUSH_RE.search(text) or XARGS_GIT_RE.search(text):
        return "block"
    if any(subcommand not in KNOWN_SUBCOMMANDS for subcommand in GIT_COMMAND_RE.findall(text)):
        return "block"
    return "none"


def run_check(command: list[str], cwd: Path) -> None:
    result = subprocess.run(command, cwd=cwd, text=True, capture_output=True, check=False)
    if result.returncode != 0:
        sys.stderr.write(result.stdout)
        sys.stderr.write(result.stderr)
        raise SystemExit(2)


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "codex"
    if mode not in BLOCK_MESSAGES:
        print(f"Unknown hook mode: {mode}", file=sys.stderr)
        return 2

    payload = json.loads(sys.stdin.read() or "{}")
    command = payload.get("tool_input", {}).get("command", "")
    decision = command_decision(command)
    if decision == "none":
        return 0
    if decision == "block":
        print(BLOCK_MESSAGES[mode], file=sys.stderr)
        return 2

    root_result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        text=True,
        capture_output=True,
        check=False,
    )
    if root_result.returncode != 0:
        sys.stderr.write(root_result.stderr)
        return 2

    playwright_dir = Path(root_result.stdout.strip()) / "playwright" / "typescript"
    run_check(["npx", "tsc", "--noEmit"], playwright_dir)
    run_check(["npm", "run", "format:check"], playwright_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""The labels that every command's help shares, and their order."""

from collections.abc import Sequence

from rich.markup import escape

ASK_FIRST = "AI agents need the user's yes"


def command_help(
    summary: str,
    *,
    console: str,
    takes: str,
    examples: Sequence[str],
    needs: str | None = None,
    ask_first: str | None = None,
    details: str | None = None,
) -> str:
    """The command list shows the first paragraph alone, so `summary` stands by itself.

    Escaped because Rich drops an unknown `[word]` without an error.
    """
    labels = [
        ("Console", console),
        ("Takes", takes),
        ("Needs", needs),
        ("Ask first", ask_first),
        *(("Example", example) for example in examples),
    ]
    lines = "\n".join(f"{label}: {text}" for label, text in labels if text)
    return escape("\n\n".join(part for part in (summary, details, lines) if part))

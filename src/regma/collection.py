"""Define collections of templates, parsing a string with the first template matching."""

from __future__ import annotations

import contextlib
import re
from typing import TYPE_CHECKING
from typing import Any

from regma.error import ParseError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from regma.template import AbstractTemplate


class TemplateCollection:
    """An ordered collection of templates, parsing a string with the first matching one.

    The value is the one of the first template parsing the string: a dictionary for a
    template, and an instance of its model for a model template:

    class Asset(Model):
        type: str = string("[a-z]+")
        code: str = string("[a-z]+")
        path = model_template("assets/{type}/{code}")

    collection = TemplateCollection(
        Template("{asset.path}/{task}", asset=Asset, task=string("[a-z]+")),
        Asset.path,
    )

    collection.parse("assets/chr/toto/rig")
    # {"asset": Asset("chr", "toto"), "task": "rig"}
    collection.parse("assets/chr/toto")
    # Asset("chr", "toto")

    The regexes of the templates are joined, so that a single match finds the first
    template matching the string among many, and the strings of its groups.
    """

    def __init__(self, *templates: AbstractTemplate[Any]) -> None:
        """Initialize the collection with its templates, in the order they are tried."""
        self._templates = templates
        self._nodes = [template.get_node() for template in templates]
        # The paths of the groups of each template from the template, by group name in
        # the regex
        self._group_paths: list[dict[str, str]] = []
        alternatives: list[str] = []
        for index, node in enumerate(self._nodes):
            # The template matches in a group named after its index, which its own
            # groups go through to keep apart from the ones of the other templates
            chain = node.to_chain().through_path(f"_{index}")
            alternatives.append(f"(?P<_{index}>{chain.to_regex()})")
            self._group_paths.append(
                {
                    f"_{index}__{group_name}": group_name.replace("__", ".")
                    for group_name in node.regex.groupindex
                }
            )

        self._regex = re.compile("|".join(alternatives))

    def __iter__(self) -> Iterator[AbstractTemplate[Any]]:
        """Iterate over the templates of the collection, in the order they are tried."""
        return iter(self._templates)

    def parse(self, raw: str) -> Any:  # noqa: ANN401
        """Return the value of the first template parsing the given string.

        Raises:
            ParseError: no template parses the string.
        """
        match = self._regex.fullmatch(raw)
        if match is None or match.lastgroup is None:
            msg = f"No template of the collection parses {raw!r}"
            raise ParseError(msg)

        index = int(match.lastgroup[1:])
        groups = {path: match[name] for name, path in self._group_paths[index].items()}
        try:
            return self._nodes[index].parse_groups(groups)
        except ParseError:
            pass

        # The first template matching the string can find a value which is not valid for
        # its fields, the next templates are then tried in turn
        for node in self._nodes[index + 1 :]:
            with contextlib.suppress(ParseError):
                return node.parse(raw)

        msg = f"No template of the collection parses {raw!r}"
        raise ParseError(msg)

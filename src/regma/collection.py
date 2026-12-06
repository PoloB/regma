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

# Trying a template of a regex resets the groups of the templates before it, so matching
# slows down with the square of the number of groups: the templates are split into
# regexes of a bounded number of groups.
_MAX_GROUPS = 100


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
        # the regexes
        self._group_paths: list[dict[str, str]] = []
        self._regexes: list[re.Pattern[str]] = []
        alternatives: list[str] = []
        group_count = 0
        for index, node in enumerate(self._nodes):
            node_regex = node.regex
            node_group_count = node_regex.groups + 1
            if alternatives and group_count + node_group_count > _MAX_GROUPS:
                self._regexes.append(re.compile("|".join(alternatives)))
                alternatives = []
                group_count = 0

            # The template matches in a group named after its index, which its own
            # groups go through to keep apart from the ones of the other templates
            chain = node.to_chain().through_path(f"_{index}")
            alternatives.append(f"(?P<_{index}>{chain.to_regex()})")
            group_count += node_group_count
            self._group_paths.append(
                {
                    f"_{index}__{group_name}": group_name.replace("__", ".")
                    for group_name in node_regex.groupindex
                }
            )

        self._regexes.append(re.compile("|".join(alternatives)))

    def __iter__(self) -> Iterator[AbstractTemplate[Any]]:
        """Iterate over the templates of the collection, in the order they are tried."""
        return iter(self._templates)

    def parse(self, raw: str) -> Any:  # noqa: ANN401
        """Return the value of the first template parsing the given string.

        Raises:
            ParseError: no template parses the string.
        """
        for regex in self._regexes:
            match = regex.match(raw)
            if match is None or match.lastgroup is None:
                continue

            index = int(match.lastgroup[1:])
            try:
                return self._nodes[index].parse_groups(
                    {
                        path: match[name]
                        for name, path in self._group_paths[index].items()
                    }
                )
            except ParseError:
                # The first template matching the string can find a value which is not
                # valid for its fields, the next templates are then tried in turn
                for node in self._nodes[index + 1 :]:
                    with contextlib.suppress(ParseError):
                        return node.parse(raw)
            break

        msg = f"No template of the collection parses {raw!r}"
        raise ParseError(msg)

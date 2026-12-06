"""Define the chain structure responsible for storing templates."""

from __future__ import annotations

import abc
import re
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import NamedTuple
from typing import TypeVar

from typing_extensions import override

from regma.core import AnyNode
from regma.core import Delimiter
from regma.error import DefinitionError
from regma.error import ParseError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from regma.template import AbstractTemplateNode


class NodeReference(NamedTuple):
    """A reference to a node, followed by a separator.

    The path is the dotted path written in the pattern, starting with the name of a
    token given to the template construction. The target is the node of the field or
    template which the path reaches from these tokens.
    """

    path: str
    target: AnyNode
    suffix: str


T_walk_value = TypeVar("T_walk_value", bound=Any)


class ChainVisitor(abc.ABC, Generic[T_walk_value]):
    """A generic chain visitor.

    You can subclass this class if you need a way to walk through the
    chain components.
    You are responsible for nesting the calls if necessary.
    """

    @abc.abstractmethod
    def walk(self, chain: Chain) -> T_walk_value:
        """Walks through the chain elements."""


class RegexBuilder(ChainVisitor[str]):
    """Builds the regex for the given chain."""

    def __init__(self) -> None:
        """Initialize the default regex builder."""
        self._seen_group_names: set[str] = set()

    @override
    def walk(self, chain: Chain) -> str:

        regexes = [re.escape(chain.start_prefix)]
        for path, target, suffix in chain.iter_field_seps():
            group_name = path.replace(".", "__")
            if group_name in self._seen_group_names:
                regexes.append(f"(?P={group_name})")
                regexes.append(re.escape(suffix))
                continue

            self._seen_group_names.add(group_name)
            sub_chain = target.get_sub_chain(path)

            sub_regex = (
                self.walk(sub_chain) if sub_chain is not None else target.to_regex()
            )
            regexes.append(rf"(?P<{group_name}>{sub_regex})")
            regexes.append(re.escape(suffix))

        return "".join(regexes)


def _match_groups(regex: re.Pattern[str], raw: str) -> dict[str, str]:
    """Return the strings which the groups of the regex match, by dotted path.

    Raises:
        ParseError: the regex does not match the string.
    """
    data = regex.fullmatch(raw)
    if not data:
        msg = f"Template regex {regex.pattern} does not match {raw}."
        raise ParseError(msg)

    # The regex groups are named after the reference paths, with __ in place of dots
    return {
        group_name.replace("__", "."): value
        for group_name, value in data.groupdict().items()
    }


def _get_target(tokens: dict[str, AnyNode], path: str) -> AnyNode:
    """Return the node which the token of the given path reaches.

    The tokens hold nodes by path, such as the fields and templates of a model by their
    dotted paths. No path goes through a token to reach the nodes it holds.
    """
    if path.startswith("_") or path.endswith("_") or "__" in path:
        msg = (
            f"Token {path} start or end with underscore or contains a double underscore"
        )
        raise DefinitionError(msg)

    if "" in path.split("."):
        message = f"Invalid token {path!r}"
        raise DefinitionError(message)

    if path in tokens:
        return tokens[path]

    token_name, _, sub_path = path.partition(".")
    if token_name in tokens:
        msg = f"Invalid token {path!r}: {token_name!r} has no {sub_path!r}"
        raise DefinitionError(msg)

    # A path holding nodes without being one, such as a model, matches nothing itself
    if any(other_path.startswith(f"{token_name}.") for other_path in tokens):
        msg = f"Token {path!r} reaches no field or template"
        raise DefinitionError(msg)

    msg = f"No element {token_name!r} provided to template"
    raise DefinitionError(msg)


class Chain:
    """Ordered sequence of template nodes."""

    @classmethod
    def from_pattern(
        cls, pattern: str, delimiter: Delimiter = Delimiter.CURLY, /, **kwargs: AnyNode
    ) -> Chain:
        """Return a chain constructed from the given pattern.

        The delimiter surrounds the tokens of the pattern.

        Raises:
            DefinitionError: the pattern has no token, or the chain is not constructed
                properly.
        """
        # The token regex captures the paths, which the split puts between separators
        prefix, *parts = delimiter.token_re().split(pattern)
        # Without tokens, a pattern only matches itself and has no purpose
        if not parts:
            msg = f"Pattern {pattern!r} has no token"
            raise DefinitionError(msg)

        return cls(
            prefix,
            [
                NodeReference(
                    parts[index], _get_target(kwargs, parts[index]), parts[index + 1]
                )
                for index in range(0, len(parts), 2)
            ],
        )

    def __init__(self, start_separator: str, field_seps: list[NodeReference]) -> None:
        """Initialize the chain."""
        self._prefix = start_separator
        self._ref_seps = field_seps

    def through_path(self, path: str) -> Chain:
        """Return a new chain where all the references go through the given path."""
        return self.__class__(
            self._prefix,
            [
                NodeReference(f"{path}.{ref_path}", target, suffix)
                for ref_path, target, suffix in self._ref_seps
            ],
        )

    @property
    def start_prefix(self) -> str:
        """Return the first prefix of the chain."""
        return self._prefix

    def iter_field_seps(self) -> Iterator[NodeReference]:
        """Return the ordered sequence of template nodes."""
        yield from self._ref_seps

    def to_regex(self) -> str:
        """Return the regex associated to the chain."""
        return RegexBuilder().walk(self)

    def format(self, value: object, owner: AbstractTemplateNode[Any]) -> str:
        """Return the formatted string of this chain.

        The value is the one of the owner of the chain: the node of the template which
        the paths of its references start from.
        """
        return self._prefix + "".join(
            [
                f"{target.format(owner.get_value(value, path))}{suffix}"
                for path, target, suffix in self._ref_seps
            ]
        )

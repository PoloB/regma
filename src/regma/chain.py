"""Define the chain structure responsible for storing templates."""

from __future__ import annotations

import abc
import collections
import re
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import TypeVar

from typing_extensions import override

from regma.core import AnyNode
from regma.core import Delimiter
from regma.error import DefinitionError
from regma.error import ParseError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from regma.template import AbstractTemplateNode


class Reference:
    """A referenced element in a chain construction."""

    def __init__(self, path: str, target: AnyNode) -> None:
        """Initialize Reference object."""
        self._path = path
        self._target = target

    @property
    def path(self) -> str:
        """Return the path of the reference.

        It is the dotted path written in the pattern, starting with the name of a token
        given to the template construction.
        """
        return self._path

    @property
    def target(self) -> AnyNode:
        """Return the referenced node.

        It is the node of the field or template which the path reaches from the tokens
        given to the template construction.
        """
        return self._target

    def to_regex(self) -> str:
        """Return the reference as a regex."""
        return self._target.to_regex()

    def format(self, value: object, owner: AbstractTemplateNode[Any]) -> str:
        """Return the formatted value for the reference.

        The value is the one of the owner of the reference: the node of the template
        whose chain holds the reference, which its path starts from.
        """
        return self._target.format(owner.get_value(value, self._path))


class RefSep:
    """A reference followed by a separator."""

    def __init__(self, reference: Reference, suffix: str) -> None:
        """Initialize the field separator."""
        self._reference = reference
        self._suffix = suffix

    @property
    def reference(self) -> Reference:
        """Return the reference."""
        return self._reference

    @property
    def suffix(self) -> str:
        """Return the suffix."""
        return self._suffix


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
        self._regexes: list[str] = []

    @override
    def walk(self, chain: Chain) -> str:

        regexes = [re.escape(chain.start_prefix)]
        for ref_sep in chain.iter_field_seps():
            reference = ref_sep.reference
            group_name = reference.path.replace(".", "__")
            if group_name in self._seen_group_names:
                regexes.append(f"(?P={group_name})")
                regexes.append(re.escape(ref_sep.suffix))
                continue

            self._seen_group_names.add(group_name)
            sub_chain = reference.target.get_sub_chain(reference.path)

            sub_regex = (
                self.walk(sub_chain) if sub_chain is not None else reference.to_regex()
            )
            regexes.append(rf"(?P<{group_name}>{sub_regex})")
            regexes.append(re.escape(ref_sep.suffix))

        return "".join(regexes)


def _nest_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Return the given dictionary keyed by dotted paths as nested dictionaries.

    The keys keep the order of their first paths.
    """
    nested_data: dict[str, Any] = {}
    data_by_parent: dict[str, dict[str, Any]] = collections.defaultdict(dict)
    for path, value in data.items():
        parent, _, sub_path = path.partition(".")
        if sub_path:
            data_by_parent[parent][sub_path] = value
            nested_data.setdefault(parent, None)
        else:
            nested_data[path] = value

    # The paths through a key take over a value given to the key itself
    for parent, sub_data in data_by_parent.items():
        nested_data[parent] = _nest_dict(sub_data)

    return nested_data


def _match_groups(regex: re.Pattern[str], raw: str) -> dict[str, Any]:
    """Return the strings which the groups of the regex match, nested by token.

    Raises:
        ParseError: the regex does not match the string.
    """
    data = regex.match(raw)
    if not data:
        msg = f"Template regex {regex.pattern} does not match {raw}."
        raise ParseError(msg)

    # The regex groups are named after the reference paths, with __ in place of dots
    groups = {
        group_name.replace("__", "."): value
        for group_name, value in data.groupdict().items()
    }
    return _nest_dict(groups)


def _get_reference(tokens: dict[str, AnyNode], path: str) -> Reference:
    """Return the reference of the token of the given path.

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
        return Reference(path, tokens[path])

    token_name, _, sub_path = path.partition(".")
    if token_name in tokens:
        msg = f"Invalid token {path!r}: {token_name!r} has no {sub_path!r}"
        raise DefinitionError(msg)

    # A path holding nodes without being one, such as a model, matches nothing itself
    if any(other_path.startswith(f"{token_name}.") for other_path in tokens):
        msg = f"Token {{{path}}} reaches no field or template"
        raise DefinitionError(msg)

    msg = f"No element {token_name!r} provided to template"
    raise DefinitionError(msg)


class Chain:
    """Ordered sequence of template nodes."""

    @classmethod
    def empty(cls) -> Chain:
        """Return an empty chain."""
        return cls("", [])

    @classmethod
    def from_pattern(cls, pattern: str, /, **kwargs: AnyNode) -> Chain:
        """Return a chain constructed from the given pattern.

        Raises:
            DefinitionError: the pattern has no token, or the chain is not constructed
                properly.
        """
        token_re = Delimiter.CURLY.token_re()
        # Without tokens, a pattern only matches itself and has no purpose
        if not token_re.search(pattern):
            msg = f"Pattern {pattern!r} has no token"
            raise DefinitionError(msg)

        chain = Chain.empty()
        cursor = 0

        for m in token_re.finditer(pattern):
            start, end = m.span()
            path: str = m.group(1)
            chain.append_separator(pattern[cursor:start])

            reference = _get_reference(kwargs, path)
            chain.append_reference(reference)
            cursor = end

        chain.append_separator(pattern[cursor:])
        return chain

    def __init__(self, start_separator: str, field_seps: list[RefSep]) -> None:
        """Initialize the chain."""
        self._prefix = start_separator
        self._ref_seps = field_seps

    def through_path(self, path: str) -> Chain:
        """Return a new chain where all the references go through the given path."""
        new_ref_seps: list[RefSep] = []
        for field_sep in self._ref_seps:
            new_ref = Reference(
                f"{path}.{field_sep.reference.path}", field_sep.reference.target
            )
            new_ref_seps.append(RefSep(new_ref, field_sep.suffix))

        return self.__class__(self._prefix, new_ref_seps)

    def append_reference(self, reference: Reference) -> None:
        """Append the given reference to the chain."""
        self._ref_seps.append(RefSep(reference, ""))

    def append_separator(self, separator: str) -> None:
        """Add the string to the end of the chain."""
        if not self._ref_seps:
            self._prefix = self._prefix + separator
        else:
            last_field_sep = self._ref_seps[-1]
            self._ref_seps[-1] = RefSep(
                last_field_sep.reference, last_field_sep.suffix + separator
            )

    @property
    def start_prefix(self) -> str:
        """Return the first prefix of the chain."""
        return self._prefix

    def iter_field_seps(self) -> Iterator[RefSep]:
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
            f"{n.reference.format(value, owner)}{n.suffix}" for n in self._ref_seps
        )

"""Define the chain structure responsible for storing templates."""

from __future__ import annotations

import abc
import re
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import TypeVar

from typing_extensions import override

from regma.core import AnyNode
from regma.core import Delimiter
from regma.core import Node
from regma.error import DefinitionError

if TYPE_CHECKING:
    from collections.abc import Iterator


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

        It is the field or the template which the path reaches from the tokens given to
        the template construction.
        """
        return self._target

    def to_regex(self) -> str:
        """Return the reference as a regex."""
        return self._target.to_regex()

    def format(self, value: object, owner: AnyNode) -> str:
        """Return the formatted value for the reference.

        The value is the one of the owner of the reference, the node which its path
        starts from, such as the template whose chain holds the reference.
        """
        return self._target.format_value(owner.get_value(value, self._path))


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


def _get_reference(tokens: dict[str, AnyNode], path: str) -> Reference:
    """Return the reference of the node which the given path reaches from the tokens.

    The tokens hold nodes by path, such as the fields and templates of a model, and the
    other paths go through a token holding nodes, such as a template.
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
        try:
            node = tokens[token_name].get_node(sub_path)
        except KeyError as e:
            msg = f"Invalid token {path!r}: {token_name!r} has no {sub_path!r}"
            raise DefinitionError(msg) from e

        return Reference(path, node)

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
            DefinitionError: the chain is not constructed properly.
        """
        token_re = Delimiter.CURLY.token_re()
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

    def get_node(self, path: str) -> AnyNode:
        """Return the node referenced with the given path, or reached through one.

        Raises:
            KeyError: no node is reached by the path.
        """
        for ref_sep in self._ref_seps:
            if ref_sep.reference.path == path:
                return ref_sep.reference.target

        # The other paths go through the node referenced with their first name
        token_name, _, sub_path = path.partition(".")
        if not sub_path:
            raise KeyError(path)

        return self.get_node(token_name).get_node(sub_path)

    def to_regex(self) -> str:
        """Return the regex associated to the chain."""
        return RegexBuilder().walk(self)

    def format(self, value: object, owner: AnyNode) -> str:
        """Return the formatted string of this chain.

        The value is the one of the owner of the chain, the node which the paths of its
        references start from.
        """
        return self._prefix + "".join(
            f"{n.reference.format(value, owner)}{n.suffix}" for n in self._ref_seps
        )


class ChainCompound(Node[object, dict[str, Any]]):
    """A reusable chain as a node to construct nested chains."""

    def __init__(self, chain: Chain) -> None:
        """Initialize the chain compound node."""
        self._chain = chain
        self._regex = self._chain.to_regex()

    @override
    def to_regex(self) -> str:
        return self._regex

    @override
    def to_chain(self) -> Chain | None:
        return self._chain

    @override
    def format_value(self, value: object) -> str:
        return self._chain.format(value, self)

    @override
    def parse_value(self, raw: dict[str, Any]) -> object:
        return raw

    @override
    def get_node(self, path: str) -> AnyNode:
        return self._chain.get_node(path)

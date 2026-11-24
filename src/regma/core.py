"""Chainable ABC, Separator, and Chain composite."""

from __future__ import annotations

import abc
import enum
import re
from enum import auto
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import TypeVar

if TYPE_CHECKING:
    from regma.chain import Chain


T_format = TypeVar("T_format", bound=Any)
T_parse = TypeVar("T_parse", bound=Any)


class Node(abc.ABC, Generic[T_format, T_parse]):
    """Anything that can participate in a template chain."""

    @abc.abstractmethod
    def to_regex(self) -> str:
        """Return the element as a regex."""

    @abc.abstractmethod
    def to_chain(self) -> Chain | None:
        """Return the element as chain, None if it has no chain of its own."""

    @abc.abstractmethod
    def format_value(self, value: T_format) -> str:
        """Format the given value to a string."""

    @abc.abstractmethod
    def parse_value(self, raw: T_parse) -> T_format:
        """Parse the given string and return the parsed value."""

    def get_sub_chain(self, path: str) -> Chain | None:
        """Return the chain of the element referenced by the given path.

        By default, the references of the chain go through the path of the element.
        """
        chain = self.to_chain()
        return None if chain is None else chain.through_path(path)

    def get_node(self, path: str) -> AnyNode:
        """Return the node reached through this element by the given path.

        Raises:
            KeyError: no node is reached by the path, as by default.
        """
        raise KeyError(path)

    def get_value(self, value: T_format, path: str) -> Any:  # noqa: ANN401
        """Return the value of the node reached by the given path from the given value.

        By default, the value holds the values of the nodes by name, such as a dict, and
        the node of the first name of a dotted path gives the value of the rest.
        """
        token_name, _, sub_path = path.partition(".")
        token_value = value[token_name]
        if not sub_path:
            return token_value

        return self.get_node(token_name).get_value(token_value, sub_path)


AnyNode = Node[Any, Any]


class Strictness(enum.Flag):
    """State the strictness of field parsing and format."""

    NONE = 0
    PARSE = auto()
    FORMAT = auto()
    ALL = PARSE | FORMAT


class Delimiter(enum.Enum):
    """Field delimiter styles for string templates.

    Examples:
    CURLY  →  {asset_source.type}/{asset_source}
    ANGLE  →  <asset_source.type>/<asset_source>
    SQUARE →  [asset_source.type]/[asset_source]
    """

    CURLY = ("{", "}")
    ANGLE = ("<", ">")
    SQUARE = ("[", "]")

    @property
    def token_open(self) -> str:
        """Return the open field of the delimiter."""
        return self.value[0]

    @property
    def token_close(self) -> str:
        """Return the close field of the delimiter."""
        return self.value[1]

    def token_re(self) -> re.Pattern[str]:
        """Compile and return the regex that matches one field placeholder."""
        o = re.escape(self.token_open)
        c = re.escape(self.token_close)
        ident = rf"[^{o}{c}]*"
        return re.compile(rf"{o}({ident}(?:\.{ident})*){c}")

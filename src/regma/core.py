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


T_value = TypeVar("T_value", bound=Any)


class Node(abc.ABC, Generic[T_value]):
    """Anything that can participate in a template chain.

    A node converts its values from and to the strings which its regex matches. The
    node of a field is a FieldNode, and templates provide theirs through get_node().
    """

    @abc.abstractmethod
    def to_regex(self) -> str:
        """Return the element as a regex."""

    @abc.abstractmethod
    def to_chain(self) -> Chain | None:
        """Return the element as chain, None if it has no chain of its own."""

    @abc.abstractmethod
    def format(self, value: T_value) -> str:
        """Format the given value to a string."""

    @abc.abstractmethod
    def parse(self, raw: str) -> T_value:
        """Parse the given string and return the parsed value.

        Raises:
            ParseError: the string does not match the element, or holds a value which
                is not valid for its field.
        """

    def get_sub_chain(self, path: str) -> Chain | None:
        """Return the chain of the element referenced by the given path.

        By default, the references of the chain go through the path of the element.
        """
        chain = self.to_chain()
        return None if chain is None else chain.through_path(path)


AnyNode = Node[Any]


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

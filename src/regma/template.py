"""Define templates used as usable object for creating bidirectional patterns."""

from __future__ import annotations

import abc
import re
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import TypeVar

from typing_extensions import override

from regma.chain import Chain
from regma.chain import _match_groups
from regma.core import Delimiter
from regma.core import Node
from regma.error import DefinitionError
from regma.field import AbstractField
from regma.field import FieldNode

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Iterator
    from collections.abc import Mapping

    from regma.core import AnyNode
    from regma.model import Model

T_value = TypeVar("T_value")


def _iter_model_nodes(
    model_cls: type[Model], prefix: str
) -> Iterator[tuple[str, AnyNode]]:
    """Yield the nodes of the fields and declared templates of the model, by path.

    The nodes of its sub-models follow, through their paths. The prefix starts all the
    paths: the path of the model followed by a dot, or nothing for the paths from the
    model itself.
    """
    for field_name, bound_field in model_cls.__typed_fields__.items():
        yield f"{prefix}{field_name}", bound_field

    for template_name, template in model_cls.__templates__.items():
        yield f"{prefix}{template_name}", template.get_node()

    for field_name, sub_model in model_cls.__model_refs__.items():
        yield from _iter_model_nodes(sub_model, f"{prefix}{field_name}.")


def _get_model_value(instance: Model, path: str) -> object:
    """Return the value of the field or declared template which the path reaches.

    The path goes through the sub-models of the instance, and the value of a template
    declared on a model is the instance of the model.
    """
    model_path, _, last_attr = path.rpartition(".")
    if model_path:
        for attr in model_path.split("."):
            instance = getattr(instance, attr)

    if last_attr in type(instance).__templates__:
        return instance

    return getattr(instance, last_attr)


def _check_missing_fields(
    template: AbstractTemplateNode[Any], models: Mapping[str, type[Model]]
) -> None:
    """Check the regex of the template captures all the fields building its value.

    Parsing builds the instance of each model token of the pattern from all the fields
    of its model, given in the models by name. A model given under an empty name builds
    the whole value, as for a model template. The other tokens are captured whole.

    Raises:
        DefinitionError: the regex of the template does not capture a field.
    """
    captured = {
        group_name.replace("__", ".") for group_name in template.regex.groupindex
    }
    token_names: Iterable[str] = (
        [""]
        if "" in models
        else {
            ref_sep.path.partition(".")[0]
            for ref_sep in template.to_chain().iter_field_seps()
        }
    )
    missing = sorted(
        path
        for token_name in token_names
        if token_name in models
        for path, node in _iter_model_nodes(
            models[token_name], f"{token_name}." if token_name else ""
        )
        # The templates declared on a model are built from its fields, which are nodes
        # of the model too
        if node.to_chain() is None and path not in captured
    )
    if missing:
        msg = f"Template {template.get_pattern()!r} does not reference fields {missing}"
        raise DefinitionError(msg)


class AbstractTemplateNode(Node[T_value]):
    """Abstract base for the nodes of the templates.

    The chains of other templates reference the node of a template: a template as a
    token, and a model template through its model.
    """

    @abc.abstractmethod
    def get_pattern(self) -> str:
        """Return the pattern string of the template."""

    @override
    @abc.abstractmethod
    def to_chain(self) -> Chain:
        """Return the chain of the pattern of the template."""

    @abc.abstractmethod
    def parse_groups(self, groups: dict[str, str]) -> T_value:
        """Return the value of the template from the strings which its groups match.

        The groups are keyed by their dotted paths from the template.

        Raises:
            ParseError: a string holds a value which is not valid for its field.
        """

    @abc.abstractmethod
    def get_value(self, value: T_value, path: str) -> object:
        """Return the value reached by the path from the value of the template."""

    @property
    def regex(self) -> re.Pattern[str]:
        """Return the regex of the template."""
        return re.compile(self.to_regex())

    @override
    def format(self, value: T_value) -> str:
        return self.to_chain().format(value, self)


class AbstractTemplate(abc.ABC, Generic[T_value]):
    """Abstract base for all templates, converting a value from and to a string.

    The node of a template does the conversions, and the chains of other templates
    reference it to build them.
    """

    @abc.abstractmethod
    def get_node(self) -> AbstractTemplateNode[T_value]:
        """Return the node of the template, used to build other templates."""

    @property
    def regex(self) -> re.Pattern[str]:
        """Return the regex matching the strings of the template."""
        return self.get_node().regex

    def parse(self, raw: str) -> T_value:
        """Return the value held by the given string.

        Raises:
            ParseError: the string does not match the template, or holds a value which
                is not valid for its field.
        """
        return self.get_node().parse(raw)

    def format(self, value: T_value) -> str:
        """Return the string holding the given value."""
        return self.get_node().format(value)


class TemplateNode(AbstractTemplateNode[dict[str, Any]]):
    """The node of a template working on dictionaries holding the value of each token.

    It references the node of each field and template token, and the nodes of the
    fields and declared templates of each model token by dotted path.
    """

    def __init__(
        self,
        pattern: str,
        delimiter: Delimiter = Delimiter.CURLY,
        /,
        **tokens: AbstractField[Any] | Template | type[Model],
    ) -> None:
        """Initialize the node from the pattern and the definitions of the tokens.

        The delimiter surrounds the tokens of the pattern.

        Raises:
            DefinitionError: the pattern has no token, a token of the pattern reaches no
                field or template, or the pattern does not reference all the fields of a
                model token.
        """
        self._pattern = pattern
        # The nodes of the fields and templates by path, the ones of a model token
        # through its name
        self._nodes: dict[str, AnyNode] = {}
        self._models: dict[str, type[Model]] = {}
        self._templates: dict[str, TemplateNode] = {}
        for token_name, token in tokens.items():
            if isinstance(token, AbstractField):
                self._nodes[token_name] = FieldNode(token)
            elif isinstance(token, Template):
                node = token.get_node()
                self._nodes[token_name] = node
                self._templates[token_name] = node
            else:
                self._models[token_name] = token
                self._nodes.update(_iter_model_nodes(token, f"{token_name}."))

        self._chain = Chain.from_pattern(pattern, delimiter, **self._nodes)
        self._regex = re.compile(self._chain.to_regex())
        _check_missing_fields(self, self._models)

    @override
    def get_pattern(self) -> str:
        return self._pattern

    @override
    def to_regex(self) -> str:
        return self._regex.pattern

    @override
    def to_chain(self) -> Chain:
        return self._chain

    @override
    def parse(self, raw: str) -> dict[str, Any]:
        return self.parse_groups(_match_groups(self._regex, raw))

    @override
    def parse_groups(self, groups: dict[str, str]) -> dict[str, Any]:
        """Return the value of the template from the strings which its groups match.

        The groups are keyed by their paths from the template. The ones of a model or
        template token are split by token, so that a model builds its instance from
        them, and a template token builds its value from them rather than matching its
        own regex.
        """
        token_groups: dict[str, dict[str, str]] = {}
        for path, value in groups.items():
            token_name, _, sub_path = path.partition(".")
            token_groups.setdefault(token_name, {})[sub_path] = value

        values: dict[str, Any] = {}
        for token_name, sub_groups in token_groups.items():
            if token_name in self._models:
                values[token_name] = self._models[token_name].from_flat_dict(sub_groups)
            elif token_name in self._templates:
                # The group of a template token holds its whole string
                del sub_groups[""]
                values[token_name] = self._templates[token_name].parse_groups(sub_groups)
            else:
                values[token_name] = self._nodes[token_name].parse(sub_groups[""])

        return values

    @override
    def get_value(self, value: dict[str, Any], path: str) -> object:
        token_name, _, sub_path = path.partition(".")
        token_value = value[token_name]
        # Only the paths of a model token are dotted, through the attributes of its
        # instance
        return _get_model_value(token_value, sub_path) if sub_path else token_value


class Template(AbstractTemplate[dict[str, Any]]):
    """A template working on dictionaries holding the value of each token.

    A token is defined by a field, another template or a model. The tokens of a model
    reach its fields and declared templates through dotted paths, and its value is an
    instance of the model:

    class Asset(Model):
        type: str = string("[a-z]+")
        code: str = string("[a-z]+")
        path = model_template("assets/{type}/{code}")

    template = Template("{asset.path}/{task}", asset=Asset, task=string("[a-z]+"))

    template.parse("assets/chr/toto/rig")
    # {"asset": Asset("chr", "toto"), "task": "rig"}

    A template token is used whole: dotted tokens only reach the elements of a model. A
    template declared on a model is reached through the model, so it is not a token.
    The values only hold the tokens of the pattern, the other tokens are ignored.

    The tokens are written between curly braces, or between the delimiters given by the
    __delimiter__ keyword, as in this template matching the same strings:

    Template(
        "<asset.path>/<task>",
        __delimiter__=Delimiter.ANGLE,
        asset=Asset,
        task=string("[a-z]+"),
    )
    """

    def __init__(
        self,
        pattern: str,
        /,
        *,
        __delimiter__: Delimiter = Delimiter.CURLY,
        **tokens: AbstractField[Any] | Template | type[Model],
    ) -> None:
        """Initialize the template from its pattern and the definitions of its tokens.

        Raises:
            DefinitionError: the pattern has no token, a token of the pattern reaches no
                field or template, or the pattern does not reference all the fields of a
                model token.
        """
        self._node = TemplateNode(pattern, __delimiter__, **tokens)

    @override
    def get_node(self) -> TemplateNode:
        return self._node

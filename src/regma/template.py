"""Define templates used as usable object for creating bidirectional patterns."""

from __future__ import annotations

import abc
import collections
import re
from typing import TYPE_CHECKING
from typing import Any
from typing import TypeVar

from typing_extensions import override

from regma.chain import Chain
from regma.core import Node
from regma.error import DefinitionError
from regma.error import ParseError
from regma.field import AbstractField
from regma.field import BoundField

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Iterable
    from collections.abc import Iterator
    from collections.abc import Mapping

    from regma.core import AnyNode
    from regma.model import Model

T_value = TypeVar("T_value")


def _nest_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Return the given dictionary keyed by dotted paths as nested dictionaries."""
    nested_data: dict[str, Any] = {}
    data_by_parent: dict[str, dict[str, Any]] = collections.defaultdict(dict)
    for path, value in data.items():
        parent, _, sub_path = path.partition(".")
        if sub_path:
            data_by_parent[parent][sub_path] = value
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


def _iter_model_nodes(
    model_cls: type[Model], prefix: str
) -> Iterator[tuple[str, AnyNode]]:
    """Yield the fields and declared templates of the model and its sub-models, by path.

    The prefix starts all the paths: the path of the model followed by a dot, or nothing
    for the paths from the model itself.
    """
    for field_name, bound_field in model_cls.__typed_fields__.items():
        yield f"{prefix}{field_name}", bound_field.field

    for template_name, template in model_cls.__templates__.items():
        yield f"{prefix}{template_name}", template

    for field_name, sub_model in model_cls.__model_refs__.items():
        yield from _iter_model_nodes(sub_model, f"{prefix}{field_name}.")


def _get_model_value(instance: Model, path: str) -> object:
    """Return the value of the field or declared template which the path reaches.

    The path goes through the sub-models of the instance, and the value of a template
    declared on a model is the instance of the model.
    """
    *attrs, last_attr = path.split(".")
    for attr in attrs:
        instance = getattr(instance, attr)

    if last_attr in type(instance).__templates__:
        return instance

    return getattr(instance, last_attr)


def _check_missing_fields(
    template: AbstractTemplate[Any], models: Mapping[str, type[Model]]
) -> None:
    """Check the regex of the template captures all the fields building its value.

    Parsing builds the value of each token of the pattern: from all the fields of its
    model for a model token, given in the models by name, or from all the fields of its
    chain for another token. A model given under an empty name builds the whole value,
    as for a model template.

    Raises:
        DefinitionError: the regex of the template does not capture a field.
    """
    captured = {
        group_name.replace("__", ".") for group_name in template.regex.groupindex
    }
    token_names: Iterable[str] = (
        [""]
        if "" in models
        else dict.fromkeys(
            ref_sep.reference.path.partition(".")[0]
            for ref_sep in template.chain.iter_field_seps()
        )
    )

    # The nodes whose values build the value of the template, by path
    nodes: list[tuple[str, AnyNode]] = []
    for token_name in token_names:
        if token_name in models:
            # The instance of a model is built from the values of all its fields
            prefix = f"{token_name}." if token_name else ""
            nodes.extend(_iter_model_nodes(models[token_name], prefix))
        else:
            nodes.append((token_name, template.get_node(token_name)))

    missing: set[str] = set()
    while nodes:
        path, node = nodes.pop()
        # The value of a template is built from all the fields of its chain, whose
        # references go through the path of the template
        chain = node.get_sub_chain(path)
        if chain is not None:
            nodes.extend(
                (ref_sep.reference.path, ref_sep.reference.target)
                for ref_sep in chain.iter_field_seps()
            )
        elif path not in captured:
            # A field has a value of its own, which the regex shall capture
            missing.add(path)

    if missing:
        msg = (
            f"Template {template.get_pattern()!r} does not reference fields "
            f"{sorted(missing)}"
        )
        raise DefinitionError(msg)


class AbstractTemplate(Node[T_value, dict[str, Any]]):
    """Abstract base for all templates, converting a value from and to a string.

    A template is also a node, so that chains can reference it: a template as a token
    of another template, and a model template through its model.
    """

    @abc.abstractmethod
    def get_pattern(self) -> str:
        """Return the pattern string of this template."""

    @override
    @abc.abstractmethod
    def to_chain(self) -> Chain:
        """Return the chain of the pattern of this template."""

    @abc.abstractmethod
    def parse(self, raw: str) -> T_value:
        """Parse this template with the given string.

        Raises:
            ParseError: the string does not match the template, or holds a value which
                is not valid for its field.
        """

    @property
    def chain(self) -> Chain:
        """Return the chain associated to this template."""
        return self.to_chain()

    @property
    def regex(self) -> re.Pattern[str]:
        """Return the regex of this template."""
        return re.compile(self.to_regex())

    def format(self, value: T_value) -> str:
        """Format this template with the given value."""
        return self.to_chain().format(value, self)

    @override
    def format_value(self, value: T_value) -> str:
        return self.format(value)


class Template(AbstractTemplate[dict[str, Any]]):
    """A template working on dictionaries holding the value of each token.

    A token is defined by a field, another template or a model, and a field of a model
    is used as its field. The tokens of a model reach its fields and declared templates
    through dotted paths, and its value is an instance of the model:

    class Asset(Model):
        type: str = string("[a-z]+")
        code: str = string("[a-z]+")
        path = model_template("assets/{type}/{code}")

    template = Template("{asset.path}/{task}", asset=Asset, task=string("[a-z]+"))

    template.parse("assets/chr/toto/rig")
    # {"asset": Asset("chr", "toto"), "task": "rig"}

    A template declared on a model is reached through the model, so it is not a token.
    The values only hold the tokens of the pattern, the other tokens are ignored.
    """

    def __init__(
        self,
        pattern: str,
        /,
        **tokens: AbstractField[Any] | BoundField[Any] | Template | type[Model],
    ) -> None:
        """Initialize the template from its pattern and the definitions of its tokens.

        Raises:
            DefinitionError: a token is neither a field, a template nor a model, a token
                of the pattern reaches no field or template, or the pattern does not
                reference all the fields building the value of a token.
        """
        self._pattern = pattern
        # The fields and templates by path, the ones of a model token through its name
        self._nodes: dict[str, AnyNode] = {}
        self._models: dict[str, type[Model]] = {}
        # The functions parsing the values of the tokens, in the order of the tokens
        self._parsers: dict[str, Callable[[Any], object]] = {}
        for token_name, token in tokens.items():
            if isinstance(token, (AbstractField, BoundField, Template)):
                # A field of a model is used as its field
                node = token.field if isinstance(token, BoundField) else token
                self._nodes[token_name] = node
                self._parsers[token_name] = node.parse_value
            elif isinstance(token, type):
                self._models[token_name] = token
                self._nodes.update(_iter_model_nodes(token, f"{token_name}."))
                self._parsers[token_name] = token.from_dict
            else:
                msg = (
                    f"Token {token_name!r} is neither a field, a template nor a model, "
                    "a model template is reached through its model"
                )
                raise DefinitionError(msg)

        self._chain = Chain.from_pattern(pattern, **self._nodes)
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
        return self.parse_value(_match_groups(self._regex, raw))

    @override
    def parse_value(self, raw: dict[str, Any]) -> dict[str, Any]:
        # The tokens missing from the pattern have no string, so no value
        return {
            token_name: parse(raw[token_name])
            for token_name, parse in self._parsers.items()
            if token_name in raw
        }

    @override
    def get_node(self, path: str) -> AnyNode:
        if path in self._nodes:
            return self._nodes[path]

        # The other paths go through a token holding nodes, such as a template
        token_name, _, sub_path = path.partition(".")
        return self._nodes[token_name].get_node(sub_path)

    @override
    def get_value(self, value: dict[str, Any], path: str) -> object:
        token_name, _, sub_path = path.partition(".")
        token_value = value[token_name]
        if not sub_path:
            return token_value

        # The instance of a model token holds the values of its fields as attributes
        if token_name in self._models:
            return _get_model_value(token_value, sub_path)

        return self._nodes[token_name].get_value(token_value, sub_path)

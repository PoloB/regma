"""Template model implementation."""

from __future__ import annotations

import collections
import re
from typing import Any
from typing import ClassVar
from typing import TypeVar
from typing import Union
from typing import cast

from typing_extensions import Self  # noqa: UP035
from typing_extensions import dataclass_transform
from typing_extensions import get_type_hints
from typing_extensions import override

from regma.chain import Chain
from regma.chain import _match_groups
from regma.core import Delimiter
from regma.error import DefinitionError
from regma.field import AbstractField
from regma.field import FieldNode
from regma.field import choice
from regma.field import custom_field
from regma.field import integer
from regma.field import string
from regma.template import AbstractTemplate
from regma.template import AbstractTemplateNode
from regma.template import _check_missing_fields
from regma.template import _get_model_value
from regma.template import _iter_model_nodes

T_mod = TypeVar("T_mod", bound="Model")


def _validate_field_name(model_cls: ModelMeta) -> None:
    for attr in (*model_cls.__model_refs__, *model_cls.__typed_fields__):
        if attr.startswith("_"):
            msg = (
                f"{model_cls.__name__}: field attribute {attr!r} cannot starts with "
                f"underscore (reserved for regex construction)"
            )
            raise DefinitionError(msg)

        if attr.endswith("_"):
            msg = (
                f"{model_cls.__name__}: field attribute {attr!r} cannot ends with "
                f"underscore (reserved for regex construction)"
            )
            raise DefinitionError(msg)

        if "__" in attr:
            msg = (
                f"{model_cls.__name__}: field attribute {attr!r} cannot contains "
                f"double underscores (reserved for regex construction)"
            )
            raise DefinitionError(msg)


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


class ModelMeta(type):
    """Validates and wires up a Model subclass at definition time.

    1. Binds the fields and sub-models declared through annotations, including the
       ones inherited from base models.
    2. Validates the field names.
    3. Binds the templates declared with :func:`model_template` to the model.
    """

    __field_names__: tuple[str, ...]
    __typed_fields__: dict[str, FieldNode[AbstractField[Any]]]
    __fields__: dict[str, FieldNode[AbstractField[Any]] | type[Model]]
    __model_refs__: dict[str, type[Model]]
    __templates__: dict[str, ModelTemplate[Any]]

    def __new__(
        mcs,
        name: str,
        bases: tuple[type, ...],
        namespace: dict[str, Any],
        **_kwargs: Any,  # noqa: ANN401
    ) -> ModelMeta:
        """Build the template model internals (fields -> bound fields, chain, regex)."""
        cls: ModelMeta = super().__new__(mcs, name, bases, namespace)

        # Skip the bare Model base itself
        if name == "Model":
            return cls

        # Create bounded field objects
        __bound_fields: dict[str, FieldNode[Any]] = {}
        __model_refs: dict[str, type[Model]] = {}
        __fields: dict[str, FieldNode[AbstractField[Any]] | type[Model]] = {}

        # First evaluate the model field references by checking annotations
        for attr, hint in get_type_hints(cls).items():
            if not isinstance(hint, type):
                continue

            # The class keeps the declared fields, including the ones of its bases
            attr_value = getattr(cls, attr, None)
            if issubclass(hint, Model) and attr_value in (None, hint):
                setattr(cls, attr, hint)
                __model_refs[attr] = hint
                __fields[attr] = hint

            elif isinstance(attr_value, AbstractField):
                bound_field = FieldNode(attr_value)
                __bound_fields[attr] = bound_field
                __fields[attr] = bound_field

        cls.__fields__ = __fields
        cls.__field_names__ = tuple(__fields)
        cls.__typed_fields__ = __bound_fields
        cls.__model_refs__ = __model_refs

        _validate_field_name(cls)

        # Bind the templates declared on the model or its bases in declaration order, so
        # that a template can use the ones declared before it
        declarations = {
            attr: value
            for base in reversed(cls.__mro__)
            for attr, value in vars(base).items()
            if isinstance(value, ModelTemplateDescriptor)
        }
        cls.__templates__ = {}
        for attr, declaration in declarations.items():
            try:
                cls.__templates__[attr] = ModelTemplate(
                    cast("type[Model]", cls),
                    declaration.pattern,
                    __delimiter__=declaration.delimiter,
                )
            except DefinitionError as e:
                msg = f"{name}.{attr}: {e}"
                raise DefinitionError(msg) from e

        return cls


def reference(model_cls: type[Model]) -> Any:  # noqa: ANN401
    """Return a model reference from the given model class."""
    return model_cls


@dataclass_transform(field_specifiers=(string, integer, choice, custom_field, reference))
class Model(metaclass=ModelMeta, fsm_validation=True):
    r"""Base class for all declarative template models.

    Subclass to declare typed fields, then use a :class:`ModelTemplate` to convert
    the model from and to a string:

    class Asset(Model):
        type: str = string("[a-zA-Z]+")
        code: str = string("\w+")

    template = ModelTemplate(Asset, "{type}_{code}")

    Parse:

        asset = template.parse("chr_toto")
        asset.type   # "chr"
        asset.code   # "toto"

    Format:

        template.format(asset)   # "chr_toto"
    """

    __dataclass_transform__: ClassVar[dict[str, Any]]
    __typed_fields__: ClassVar[dict[str, FieldNode[AbstractField[Any]]]]
    __field_names__: ClassVar[tuple[str, ...]]
    __fields__: ClassVar[dict[str, Union[FieldNode[AbstractField[Any]], type[Model]]]]  # noqa: UP007 due to python 3.9 not supporting the | annotation
    __model_refs__: ClassVar[dict[str, type[Model]]]
    __templates__: ClassVar[dict[str, ModelTemplate[Any]]]

    def __init__(self, /, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401
        """Initialize the template model with given kwargs arguments."""
        field_names = self.__field_names__

        if len(args) > len(field_names):
            msg = f"Expected at most {len(field_names)} arguments, got {len(args)}"
            raise TypeError(msg)

        all_kwargs: dict[str, Any] = kwargs
        if args:
            all_kwargs = dict(zip(field_names, args))  # noqa: B905 due to python 3.9 not supporting zip strict
            for field_name, value in kwargs.items():
                if field_name in all_kwargs:
                    msg = f"Argument '{field_name}' provided more than once"
                    raise TypeError(msg)
                all_kwargs[field_name] = value

        for field_name in field_names:
            if field_name in all_kwargs:
                setattr(self, field_name, all_kwargs[field_name])
            else:
                msg = f"Missing required field: '{field_name}'"
                raise TypeError(msg)

    def __eq__(self, other: object) -> bool:
        """Return true if two models are equal (have the same values)."""
        # The instances of a sub-class differ from the ones of its base, as their hash
        if type(other) is not type(self):
            return NotImplemented
        # All fields should be equals
        # Start with value fields to quicly eliminate two different objects
        for field_name in self.__fields__:
            if getattr(self, field_name) != getattr(other, field_name):
                return False

        return True

    def __hash__(self) -> int:
        """Return hash of model."""
        return hash((type(self), *(getattr(self, attr) for attr in self.__fields__)))

    def __repr__(self) -> str:
        """Return formatted representation of model."""
        kwargs_str = ", ".join(
            f"{field_name}={getattr(self, field_name)!r}"
            for field_name in self.__fields__
        )
        return f"{self.__class__.__name__}({kwargs_str})"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Return a model from a dictionary nesting the data of its sub-models.

        Each value is parsed and validated by its field, as when parsing a template, and
        the keys which are not fields of the model are ignored:

        Asset.from_dict({"project": {"name": "foo"}, "code": "bar"})

        Raises:
            ParseError: a value is not valid for its field.
            TypeError: a field has no value.
        """
        # The model reports the missing fields when instantiated
        kwargs: dict[str, Any] = {
            field_name: field.parse(data[field_name])
            for field_name, field in cls.__typed_fields__.items()
            if field_name in data
        }
        kwargs.update(
            (field_name, model_cls.from_dict(data[field_name]))
            for field_name, model_cls in cls.__model_refs__.items()
            if field_name in data
        )
        return cls(**kwargs)

    @classmethod
    def from_flat_dict(cls, data: dict[str, Any]) -> Self:
        """Return a model from a dictionary keyed by the dotted paths of the fields.

        The paths are the ones of the template tokens, and the values are handled as in
        :meth:`from_dict`:

        Asset.from_flat_dict({"project.name": "foo", "code": "bar"})

        Raises:
            ParseError: a value is not valid for its field.
            TypeError: a field has no value.
        """
        return cls.from_dict(_nest_dict(data))

    def to_dict(self) -> dict[str, Any]:
        """Return the values of the fields, nesting the ones of the sub-models.

        The dictionary is structured as expected by :meth:`from_dict`.
        """
        data: dict[str, Any] = {}
        for field_name in self.__fields__:
            value = getattr(self, field_name)
            data[field_name] = (
                value.to_dict() if field_name in self.__model_refs__ else value
            )

        return data

    def to_flat_dict(self) -> dict[str, Any]:
        """Return the values of the fields keyed by their dotted paths.

        The dictionary is structured as expected by :meth:`from_flat_dict`.
        """
        data: dict[str, Any] = {}
        for field_name in self.__fields__:
            value = getattr(self, field_name)
            if field_name in self.__model_refs__:
                data.update(
                    (f"{field_name}.{path}", sub_value)
                    for path, sub_value in value.to_flat_dict().items()
                )
            else:
                data[field_name] = value

        return data


class ModelTemplateNode(AbstractTemplateNode[T_mod]):
    """The node of a template working on the instances of a model.

    It stands for its model in the chains of other templates: its references go through
    the path of the model, and its value is the instance of the model.
    """

    def __init__(
        self,
        model_cls: type[T_mod],
        pattern: str,
        delimiter: Delimiter = Delimiter.CURLY,
    ) -> None:
        """Initialize the node from the fields and declared templates of the model.

        The delimiter surrounds the tokens of the pattern.

        Raises:
            DefinitionError: the pattern has no token, a token is not a model field or
                declared template, or a field has no token.
        """
        self._model = model_cls
        self._pattern = pattern
        self._chain = Chain.from_pattern(
            pattern, delimiter, **dict(_iter_model_nodes(model_cls, ""))
        )
        self._regex = re.compile(self._chain.to_regex())
        # The model builds the whole value of the template
        _check_missing_fields(self, {"": model_cls})

    @property
    def model(self) -> type[T_mod]:
        """Return the model object of this template."""
        return self._model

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
    def parse(self, raw: str) -> T_mod:
        return self.parse_groups(_match_groups(self._regex, raw))

    @override
    def parse_groups(self, groups: dict[str, str]) -> T_mod:
        return self._model.from_flat_dict(groups)

    @override
    def get_sub_chain(self, path: str) -> Chain:
        # A model template stands for its model, whose path its own path extends
        model_path = path.rpartition(".")[0]
        return self._chain.through_path(model_path) if model_path else self._chain

    @override
    def get_value(self, value: T_mod, path: str) -> object:
        return _get_model_value(value, path)


class ModelTemplate(AbstractTemplate[T_mod]):
    r"""A template working on the instances of a model.

    The tokens of the pattern are the fields of the model, or the fields of its
    sub-models through a dotted path. A token can also be a template declared with
    :func:`model_template` on the model or its sub-models, matching its own pattern
    whose fields are the ones of the model declaring it. All the fields shall be
    referenced so that parsing can rebuild the model:

    class Asset(Model):
        type: str = string("[a-zA-Z]+")
        code: str = string("\w+")

    class AssetFile(Model):
        asset: Asset
        version: int = integer()

    template = ModelTemplate(AssetFile, "/{asset.type}/{asset.code}_{version}")

    The tokens are written between curly braces, or between the delimiters given by the
    __delimiter__ keyword:

    ModelTemplate(
        AssetFile, "/<asset.type>/<asset.code>_<version>", __delimiter__=Delimiter.ANGLE
    )

    A model template is not a token of other templates. They reach it through its model
    instead.
    """

    def __init__(
        self,
        model_cls: type[T_mod],
        pattern: str,
        *,
        __delimiter__: Delimiter = Delimiter.CURLY,
    ) -> None:
        """Initialize the template from the fields and declared templates of the model.

        Raises:
            DefinitionError: the pattern has no token, a token is not a model field or
                declared template, or a field has no token.
        """
        self._node = ModelTemplateNode(model_cls, pattern, __delimiter__)

    @override
    def get_node(self) -> ModelTemplateNode[T_mod]:
        return self._node


class ModelTemplateDescriptor:
    """Declaration of a template in the body of the model it works on."""

    def __init__(self, pattern: str, delimiter: Delimiter = Delimiter.CURLY) -> None:
        """Initialize the declaration with the pattern and delimiter of the template."""
        self._pattern = pattern
        self._delimiter = delimiter
        self._template_name = ""

    @property
    def pattern(self) -> str:
        """Return the pattern of the declared template."""
        return self._pattern

    @property
    def delimiter(self) -> Delimiter:
        """Return the delimiter surrounding the tokens of the pattern."""
        return self._delimiter

    def __set_name__(self, owner: type[Model], name: str) -> None:
        """Keep the attribute name, the model metaclass binds the template."""
        self._template_name = name

    def __get__(self, instance: object, owner: type[T_mod]) -> ModelTemplate[T_mod]:
        """Return the template bound to the model it is accessed from."""
        return owner.__templates__[self._template_name]


def model_template(
    pattern: str, *, __delimiter__: Delimiter = Delimiter.CURLY
) -> ModelTemplateDescriptor:
    """Declare a template in the body of the model it works on.

    The tokens are written between curly braces, or between the delimiters given by the
    __delimiter__ keyword, as for :class:`ModelTemplate`.

    The template is reached from the model or its instances. Other templates can use
    it through its name, prefixed by the path of the sub-model declaring it:

    class Project(Model):
        name: str = string("[a-z]+")
        folder = model_template("/root/{name}")

    class Asset(Model):
        project: Project
        code: str = string("[a-z]+")
        folder = model_template("{project.folder}/{code}")

    Asset.folder.parse("/root/foo/bar")  # Asset(Project("foo"), "bar")
    """
    return ModelTemplateDescriptor(pattern, __delimiter__)

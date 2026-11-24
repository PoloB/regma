"""Definition of fields to be used in template models."""

from __future__ import annotations

import abc
import re
from typing import Any
from typing import Generic
from typing import TypeVar

from typing_extensions import override

from regma.core import Node
from regma.core import Strictness
from regma.error import DefinitionError
from regma.error import FormatError
from regma.error import ParseError
from regma.error import ValidationError

T_field = TypeVar("T_field", bound=Any)


class AbstractField(Node[T_field, str]):
    """Abstract base for all atomic fields.

    A field is also a node, so that templates can use it as a token.
    """

    def __init__(self, strictness: Strictness = Strictness.ALL) -> None:
        """Initialize the field."""
        self._strictness = strictness
        self._strict_format = bool(strictness & Strictness.FORMAT)
        self._strict_parse = bool(strictness & Strictness.PARSE)

    @property
    def strictness(self) -> Strictness:
        """Return the strictness of the field."""
        return self._strictness

    @override
    @abc.abstractmethod
    def to_regex(self) -> str:
        """Return the regex for this field."""

    @override
    def to_chain(self) -> None:
        return None

    @abc.abstractmethod
    def get_supported_types(self) -> tuple[type[T_field]]:
        """Return the supported types of the field."""

    @abc.abstractmethod
    def validate(self, value: T_field) -> None:
        """Raising ValidationError if the value is not valid."""

    @abc.abstractmethod
    def _parse_value(self, raw: str) -> T_field:
        """Return the parsed value from the given string."""

    @abc.abstractmethod
    def _format_value(self, value: T_field) -> str:
        """Return the formatted value for the given string."""

    @override
    def parse_value(self, raw: str) -> T_field:
        """Parse the value, handling validation."""
        try:
            value = self._parse_value(raw)
        except Exception as e:
            raise ParseError from e

        if self._strict_parse:
            try:
                self.validate(value)
            except ValidationError as e:
                raise ParseError from e

        return value

    @override
    def format_value(self, value: T_field) -> str:
        """Format the value to string, handling validation."""
        if self._strict_format:
            try:
                self.validate(value)
            except ValidationError as e:
                raise FormatError from e

        try:
            return self._format_value(value)
        except Exception as e:
            raise FormatError from e


class BoundField(Node[T_field, str], Generic[T_field]):
    """A field bound to a template model through an attribute."""

    def __init__(self, field_name: str, field: AbstractField[T_field]) -> None:
        """Initialize the bound field.

        The field name is the name of the attribute the field is bound to.

        For example, in the following template model:

        class ExampleModel(TemplateModel):
            __template__ = "{test}"
            test: str = StrField(".+")

        The field name is 'test' and the field is StrField(".+")
        """
        self._field_name = field_name
        self._field = field

    @property
    def field_name(self) -> str:
        """Return the name of the bound field."""
        return self._field_name

    @property
    def field(self) -> AbstractField[T_field]:
        """Return the bound field."""
        return self._field

    @override
    def to_regex(self) -> str:
        return self._field.to_regex()

    @override
    def format_value(self, value: T_field) -> str:
        return self._field.format_value(value)

    @override
    def parse_value(self, raw: str) -> T_field:
        return self._field.parse_value(raw)

    @override
    def to_chain(self) -> None:
        return None


class PatternField(AbstractField[T_field], abc.ABC):
    """Generic field matching a regex."""

    def __init__(self, pattern: str, strictness: Strictness = Strictness.ALL) -> None:
        """Initialize the field."""
        super().__init__(strictness)
        self._pattern = pattern

    @property
    def pattern(self) -> str:
        """Return the pattern for this field."""
        return self._pattern

    @override
    def to_regex(self) -> str:
        return self.pattern


class StrField(PatternField[str]):
    """A string field."""

    @override
    def get_supported_types(self) -> tuple[type[str]]:
        return (str,)

    @override
    def validate(self, value: str) -> None:
        if not re.match(self.pattern, value):
            msg = f"Value {value} does not match pattern {self.pattern}"
            raise ValidationError(msg)

    @override
    def _parse_value(self, raw: str) -> str:
        return raw

    @override
    def _format_value(self, value: str) -> str:
        return value


def string(pattern: str, strictness: Strictness = Strictness.ALL) -> Any:  # noqa: ANN401
    """Return a string field."""
    return StrField(pattern, strictness=strictness)


class IntField(PatternField[int]):
    """An integer field."""

    def __init__(
        self,
        minimum: int | None = None,
        maximum: int | None = None,
        padding: int | None = None,
        strictness: Strictness = Strictness.ALL,
    ) -> None:
        """Initialize the field."""
        if minimum is not None and maximum is not None and minimum > maximum:
            msg = f"Minimum value is greater than maximum: {minimum} > {maximum}"
            raise DefinitionError(msg)

        pattern = (
            rf"\d{{{padding}}}"
            if padding is not None and strictness & Strictness.PARSE
            else r"\d+"
        )
        super().__init__(pattern, strictness=strictness)
        self._min_val = minimum
        self._max_val = maximum
        self._padding = padding

    @property
    def min_value(self) -> int | None:
        """Return the minimum value."""
        return self._min_val

    @property
    def max_value(self) -> int | None:
        """Return the maximum value."""
        return self._max_val

    @property
    def padding(self) -> int | None:
        """Return the padding."""
        return self._padding

    @override
    def get_supported_types(self) -> tuple[type[int]]:
        return (int,)

    @override
    def validate(self, value: int) -> None:
        # Check min and max
        if self._min_val is not None and value < self._min_val:
            msg = f"{value} < min {self._min_val}"
            raise ValidationError(msg)
        if self._max_val is not None and value > self._max_val:
            msg = f"{value} > max {self._max_val}"
            raise ValidationError(msg)

        # Check the padding, handling minus number
        if self._padding is not None and len(str(abs(value))) > self._padding:
            msg = f"{value} has not a padding of {self._padding}"
            raise ValidationError(msg)

    @override
    def _parse_value(self, raw: str) -> int:
        return int(raw)

    @override
    def _format_value(self, value: int) -> str:
        return (
            str(value).zfill(self._padding) if self._padding is not None else str(value)
        )


def integer(
    minimum: int | None = None, maximum: int | None = None, padding: int | None = None
) -> Any:  # noqa: ANN401
    """Return an integer field."""
    return IntField(minimum=minimum, maximum=maximum, padding=padding)


class ChoiceField(PatternField[str]):
    """A choice field."""

    def __init__(
        self, choices: list[str], strictness: Strictness = Strictness.ALL
    ) -> None:
        """Initialize the field."""
        self.choices = choices
        pattern = "|".join(re.escape(c) for c in self.choices)
        super().__init__(rf"(?:{pattern})", strictness=strictness)

    @override
    def get_supported_types(self) -> tuple[type[str]]:
        return (str,)

    @override
    def validate(self, value: str) -> None:
        if value not in self.choices:
            msg = f"{value} is not a valid choice."
            raise ValidationError(msg)

    @override
    def _parse_value(self, raw: str) -> str:
        return raw

    @override
    def _format_value(self, value: str) -> str:
        return value


def choice(choices: list[str]) -> Any:  # noqa: ANN401
    """Return a choice field."""
    return ChoiceField(choices)


class CustomField(AbstractField[T_field]):
    """A custom field wrapping the given definition."""

    def __init__(
        self, field: AbstractField[T_field], strictness: Strictness = Strictness.ALL
    ) -> None:
        """Initialize the field."""
        super().__init__(strictness=strictness)
        self._custom_field = field

    @property
    def field(self) -> AbstractField[T_field]:
        """Return the custom field."""
        return self._custom_field

    @override
    def to_regex(self) -> str:
        return self._custom_field.to_regex()

    @override
    def get_supported_types(self) -> tuple[type[T_field]]:
        return self._custom_field.get_supported_types()

    @override
    def validate(self, value: T_field) -> None:
        return self._custom_field.validate(value)

    @override
    def _parse_value(self, raw: str) -> T_field:
        return self._custom_field.parse_value(raw)

    @override
    def _format_value(self, value: T_field) -> str:
        return self._custom_field.format_value(value)


def custom_field(field: AbstractField[T_field]) -> Any:  # noqa: ANN401
    """Return a custom field wrapping the given definition."""
    return CustomField(field)

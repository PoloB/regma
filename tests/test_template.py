"""Tests for templates."""

from typing import Any

import pytest

from regma import DefinitionError
from regma import Delimiter
from regma import FormatError
from regma import Model
from regma import ParseError
from regma import Template
from regma import integer
from regma import model_template
from regma import reference
from regma import string
from regma.field import StrField


class AssetModel(Model):
    """Model declaring templates."""

    type: str = string(r"[a-z]+")
    code: str = string(r"[a-z]+")
    name = model_template("{type}_{code}")
    folder = model_template("/root/{type}/{code}")


class VariantModel(Model):
    """Model with a sub-model, declaring a template using the ones of the sub-model."""

    asset: AssetModel = reference(AssetModel)
    code: str = string(r"[a-z]+")
    folder = model_template("{asset.folder}/variant_{code}")


class VersionModel(Model):
    """Model of a padded number."""

    number: int = integer(maximum=500, padding=3)
    name = model_template("v{number}")


def test_template_init() -> None:
    """A template shall initialize correctly."""
    field = StrField(r"\w+")
    template = Template("{field}", field=field)
    assert template.get_node().get_pattern() == r"{field}"


def test_template_fails_without_token() -> None:
    """A template shall have tokens, which give it its purpose."""
    with pytest.raises(DefinitionError, match="Pattern 'abc' has no token"):
        Template("abc", a=string("a"))


@pytest.mark.parametrize(
    ("template", "regex"),
    [
        (Template("{a}", a=StrField(r"\w+")), r"(?P<a>\w+)"),
        (
            Template(
                "{t}_{a}_{t}",
                t=Template("{a}_{b}", a=StrField(r"a"), b=StrField(r"b")),
                a=StrField(r"a"),
            ),
            r"(?P<t>(?P<t__a>a)_(?P<t__b>b))_(?P<a>a)_(?P=t)",
        ),
    ],
)
def test_template_regex(template: Template, regex: str) -> None:
    """Test a template return the correct regex."""
    assert template.regex.pattern == regex


@pytest.mark.parametrize(
    ("template", "value", "result"),
    [
        (Template("{a}", a=StrField(r"\w+")), {"a": "test"}, "test"),
        (
            Template(
                "{t}_{a}",
                t=Template("{a}_{b}", a=StrField(r"a"), b=StrField(r"b")),
                a=StrField(r"a"),
            ),
            {"t": {"a": "a", "b": "b"}, "a": "a"},
            "a_b_a",
        ),
        (
            Template(
                "{t}/{t}", t=Template("{a}_{b}", a=StrField(r"a"), b=StrField(r"b"))
            ),
            {"t": {"a": "a", "b": "b"}},
            "a_b/a_b",
        ),
    ],
)
def test_template_format(template: Template, value: dict[str, Any], result: str) -> None:
    """Test a template format."""
    assert template.format(value) == result


@pytest.mark.parametrize(
    ("template", "value", "result"),
    [
        (Template("{a}", a=StrField(r"\w+")), "test", {"a": "test"}),
        (
            Template(
                "{t}_{a}",
                t=Template("{a}_{b}", a=StrField(r"a"), b=StrField(r"b")),
                a=StrField(r"a"),
            ),
            "a_b_a",
            {"t": {"a": "a", "b": "b"}, "a": "a"},
        ),
        (
            Template(
                "{t}/{t}", t=Template("{a}_{b}", a=StrField(r"a"), b=StrField(r"b"))
            ),
            "a_b/a_b",
            {"t": {"a": "a", "b": "b"}},
        ),
    ],
)
def test_template_parse(template: Template, value: str, result: dict[str, Any]) -> None:
    """Test a template parse."""
    assert template.parse(value) == result


def test_template_parse_fail() -> None:
    """Test a template raise ParseError if regex does not match."""
    template = Template("{a}", a=StrField(r"\d+"))

    with pytest.raises(ParseError):
        template.parse("abc")


def test_template_parse_matches_whole_string() -> None:
    """A string with text after the template shall not parse."""
    template = Template("{a}/{b}", a=StrField("[a-z]+"), b=StrField("[a-z]+"))

    with pytest.raises(ParseError):
        template.parse("x/y/z")


def test_template_parses_values_of_nested_templates() -> None:
    """The value of a template token shall be the value of that template."""
    number = Template("{n}", n=integer())
    template = Template(
        "{a}/{b}/{asset.name}", a=number, b=Template("{c}", c=number), asset=AssetModel
    )
    value = {"a": {"n": 1}, "b": {"c": {"n": 2}}, "asset": AssetModel("chr", "toto")}

    assert template.parse("1/2/chr_toto") == value
    assert template.format(value) == "1/2/chr_toto"


def test_template_uses_given_delimiter() -> None:
    """The tokens shall be written between the delimiters given to the template.

    The other delimiters are separators, and the templates it uses keep their own.
    """
    template = Template(
        "{<asset.name>}/[<task>]",
        __delimiter__=Delimiter.ANGLE,
        asset=AssetModel,
        task=string(r"[a-z]+"),
    )
    value = {"asset": AssetModel("chr", "toto"), "task": "rig"}

    assert template.parse("{chr_toto}/[rig]") == value
    assert template.format(value) == "{chr_toto}/[rig]"


def test_template_tokens_can_take_the_names_of_its_parameters() -> None:
    """The tokens shall not clash with the parameters taken along with them.

    The template, its node and its chain take these parameters positionally, apart
    from __delimiter__, whose underscores no token name can have.
    """
    word = string(r"[a-z]+")
    template = Template(
        "<self>/<cls>/<pattern>/<delimiter>",
        __delimiter__=Delimiter.ANGLE,
        self=word,
        cls=word,
        pattern=word,
        delimiter=word,
    )
    value = {"self": "a", "cls": "b", "pattern": "c", "delimiter": "d"}

    assert template.parse("a/b/c/d") == value
    assert template.format(value) == "a/b/c/d"


def test_template_fails_reaching_tokens_of_template_token() -> None:
    """A template token is used whole, so dotted tokens cannot reach its tokens."""
    with pytest.raises(DefinitionError, match="'t' has no 'b'"):
        Template("{t}/{t.b}", t=Template("{a}_{b}", a=string("a"), b=string("b")))


def test_template_uses_model_field_as_field() -> None:
    """A field of a model given as a token shall be used as its field."""
    # Type checkers see a field of a model as the type of its values
    template = Template("{kind}", kind=AssetModel.type)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]

    assert template.regex.pattern == r"(?P<kind>[a-z]+)"
    assert template.parse("chr") == {"kind": "chr"}
    assert template.format({"kind": "chr"}) == "chr"


def test_template_model_token_reaches_fields() -> None:
    """A model token shall reach the fields of the model through dotted tokens."""
    template = Template("{asset.type}/{asset.code}", asset=AssetModel)
    asset = AssetModel("chr", "toto")

    assert template.regex.pattern == r"(?P<asset__type>[a-z]+)/(?P<asset__code>[a-z]+)"
    assert template.parse("chr/toto") == {"asset": asset}
    assert template.format({"asset": asset}) == "chr/toto"


def test_template_model_token_reaches_declared_templates() -> None:
    """A model token shall reach the templates declared on the model and sub-models."""
    template = Template(
        "{variant.folder}/{variant.asset.name}_{variant.code}", variant=VariantModel
    )
    variant = VariantModel(AssetModel("chr", "toto"), "red")

    # The declared templates are kept as tokens of the template
    assert [
        ref_sep.path for ref_sep in template.get_node().to_chain().iter_field_seps()
    ] == ["variant.folder", "variant.asset.name", "variant.code"]
    assert template.format({"variant": variant}) == (
        "/root/chr/toto/variant_red/chr_toto_red"
    )
    assert template.parse("/root/chr/toto/variant_red/chr_toto_red") == {
        "variant": variant
    }
    with pytest.raises(ParseError):
        template.parse("/root/chr/toto/variant_red/chr_titi_red")


def test_template_mixes_fields_and_model_tokens() -> None:
    """The value of a template shall hold a model instance for each model token."""
    template = Template(
        "{variant.folder}/task_{task}/{version.name}",
        variant=VariantModel,
        task=string(r"[a-z]+"),
        version=VersionModel,
    )
    value = {
        "variant": VariantModel(AssetModel("chr", "toto"), "red"),
        "task": "rig",
        "version": VersionModel(3),
    }
    path = "/root/chr/toto/variant_red/task_rig/v003"
    parsed = template.parse(path)

    assert template.format(value) == path
    assert parsed == value
    assert type(parsed["version"]) is VersionModel
    # The values follow the order of the tokens in the pattern
    assert list(parsed) == ["variant", "task", "version"]


def test_template_ignores_tokens_missing_from_pattern() -> None:
    """The tokens which are not in the pattern shall have no value."""
    template = Template(
        "{asset.name}", asset=AssetModel, version=VersionModel, task=string(r"[a-z]+")
    )
    asset = AssetModel("chr", "toto")

    assert template.parse("chr_toto") == {"asset": asset}
    assert template.format({"asset": asset}) == "chr_toto"


def test_template_validates_model_values() -> None:
    """The values of the model fields shall be validated as in model templates."""
    template = Template("{version.name}", version=VersionModel)

    with pytest.raises(FormatError):
        template.format({"version": VersionModel(600)})
    with pytest.raises(ParseError):
        template.parse("v600")


def test_template_fails_referencing_whole_model() -> None:
    """A model has no pattern of its own, so a token cannot be the whole model."""
    with pytest.raises(DefinitionError, match="Token 'asset' reaches no field"):
        Template("{asset}", asset=AssetModel)

    with pytest.raises(DefinitionError, match=r"Token 'variant\.asset' reaches no"):
        Template("{variant.asset}/{variant.code}", variant=VariantModel)


def test_template_fails_with_missing_model_field() -> None:
    """A template shall capture all the fields of a model to build its instance."""
    with pytest.raises(DefinitionError, match=r"\['variant\.asset\.code'\]"):
        Template("{variant.asset.type}/{variant.code}", variant=VariantModel)


def test_template_fails_referencing_unknown_element_of_model() -> None:
    """A token reaching neither a field nor a template of a model shall fail."""
    with pytest.raises(DefinitionError):
        Template("{asset.nope}", asset=AssetModel)

    with pytest.raises(DefinitionError):
        Template("{variant.nope.name}", variant=VariantModel)


def test_template_cannot_reach_through_declared_template() -> None:
    """A declared template stands for its model, so tokens cannot go through it."""
    with pytest.raises(DefinitionError, match="reaches no field or template"):
        Template("{asset.folder.type}", asset=AssetModel)

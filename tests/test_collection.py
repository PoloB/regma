"""Tests for template collections."""

import pytest

from regma import Model
from regma import ParseError
from regma import Template
from regma import TemplateCollection
from regma import integer
from regma import model_template
from regma import reference
from regma import string

word = string(r"[a-z]+")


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


def test_collection_parses_with_first_matching_template() -> None:
    """The value shall be the one of the first template parsing the string.

    A template gives a dictionary, and a model template an instance of its model.
    """
    collection = TemplateCollection(
        Template("{variant.folder}/{task}", variant=VariantModel, task=word),
        VariantModel.folder,
        AssetModel.folder,
    )
    asset = AssetModel("chr", "toto")
    variant = VariantModel(asset, "red")

    assert collection.parse("/root/chr/toto/variant_red/rig") == {
        "variant": variant,
        "task": "rig",
    }
    assert collection.parse("/root/chr/toto/variant_red") == variant
    assert collection.parse("/root/chr/toto") == asset


def test_collection_tries_templates_in_order() -> None:
    """The first template parsing the string shall give its value, whatever the next."""
    first = Template("{a}_{b}", a=word, b=word)
    second = Template("{c}_{d}", c=word, d=word)

    assert TemplateCollection(first, second).parse("x_y") == {"a": "x", "b": "y"}
    assert TemplateCollection(second, first).parse("x_y") == {"c": "x", "d": "y"}


def test_collection_keeps_groups_of_templates_apart() -> None:
    """The templates shall match their own strings, whatever the tokens of the others.

    A token used twice in a pattern matches the same string twice in its template only.
    """
    pair = Template("{a}_{b}", a=word, b=word)
    collection = TemplateCollection(
        Template("{a}_{a}", a=word),
        Template("{pair}/{pair}", pair=pair),
        Template("{a}_{b}", a=word, b=word),
    )

    assert collection.parse("x_x") == {"a": "x"}
    assert collection.parse("x_y/x_y") == {"pair": {"a": "x", "b": "y"}}
    assert collection.parse("x_y") == {"a": "x", "b": "y"}
    with pytest.raises(ParseError):
        collection.parse("x_y/x_z")


def test_collection_matches_whole_string() -> None:
    """A template matching only the start of a string shall not parse it."""
    collection = TemplateCollection(
        Template("{a}", a=word), Template("{a}/{b}", a=word, b=word)
    )

    assert collection.parse("x/y") == {"a": "x", "b": "y"}
    with pytest.raises(ParseError):
        collection.parse("x/y/")


def test_collection_tries_next_templates_when_value_is_invalid() -> None:
    """A template matching a string holding an invalid value shall give way."""
    collection = TemplateCollection(
        VersionModel.name, Template("v{number}", number=integer())
    )

    assert collection.parse("v042") == VersionModel(42)
    assert collection.parse("v600") == {"number": 600}


def test_collection_fails_without_template_parsing_string() -> None:
    """A string which no template parses shall raise a ParseError."""
    collection = TemplateCollection(AssetModel.name, VersionModel.name)

    with pytest.raises(ParseError, match="No template of the collection parses 'v600'"):
        collection.parse("v600")
    with pytest.raises(ParseError):
        collection.parse("/root")


def test_collection_iterates_over_its_templates() -> None:
    """The collection iterates over its templates, in the order they are tried."""
    templates = (Template("{a}_{b}", a=word, b=word), AssetModel.name)
    assert tuple(TemplateCollection(*templates)) == templates


def test_empty_collection_parses_nothing() -> None:
    """A collection without templates shall parse no string."""
    collection = TemplateCollection()

    with pytest.raises(ParseError):
        collection.parse("")


def test_collection_parses_with_many_templates() -> None:
    """All the templates shall be tried, however many groups their regexes have."""
    number = integer(maximum=500)
    collection = TemplateCollection(
        *(Template(f"{index}_{{n}}", n=number) for index in range(200)),
        Template("0_{n}", n=integer()),
    )

    assert collection.parse("0_42") == {"n": 42}
    assert collection.parse("199_42") == {"n": 42}
    # The first template finds an invalid value, the last one parses it
    assert collection.parse("0_600") == {"n": 600}
    with pytest.raises(ParseError):
        collection.parse("200_42")

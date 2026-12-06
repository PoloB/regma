"""Test the validation of models."""

from __future__ import annotations

import re

import greenery
import pytest

from regma import Model
from regma import Template
from regma import TemplateCollection
from regma import integer
from regma import model_template
from regma import string
from regma.chain import Chain
from regma.error import ValidityError
from regma.field import FieldNode
from regma.field import StrField
from regma.fsm import CollisionResult
from regma.fsm import FsmBuilder
from regma.fsm import FsmRegexCache
from regma.fsm import compute_collision
from regma.fsm import validate
from regma.fsm import validate_collection_has_no_overlap
from regma.fsm import validate_template_has_no_collision
from regma.fsm import validate_template_has_no_empty_token

word = string(r"[a-z]+")


class AssetModel(Model):
    """Model declaring a template."""

    type: str = string(r"[a-z]+")
    code: str = string(r"[a-z]+")
    folder = model_template("{type}/{code}")


@pytest.fixture
def fsm_builder() -> FsmBuilder:
    """Return a FsmNodeBuilder object."""
    return FsmBuilder(FsmRegexCache())


@pytest.fixture
def simple_test_template() -> Template:
    """Return a simple test template."""
    return Template("{test}", test=string(".+"))


def test_fsm_builder_cache() -> None:
    """Verify the cache of fsm builder is working."""
    fsm_cache = FsmRegexCache()
    fsm_builder = FsmBuilder(fsm_cache)
    regex = FieldNode(StrField(".+")).to_regex()
    fsm = fsm_builder.build_fsm(regex)
    assert isinstance(fsm, greenery.Fsm)
    assert fsm_cache.get_fsm(regex) is fsm
    cached_fsm = fsm_builder.build_fsm(regex)
    assert cached_fsm is fsm


def test_separator_only_chain_is_always_valid(fsm_builder: FsmBuilder) -> None:
    """Make sure a separator only chain is always valid."""
    result = compute_collision(Chain("test", []), fsm_builder)
    assert isinstance(result, CollisionResult)
    assert not result.has_collision()


def test_simple_model_has_no_empty_tokens(
    fsm_builder: FsmBuilder, simple_test_template: Template
) -> None:
    """Test the simple model has no empty tokens."""
    validate_template_has_no_empty_token(fsm_builder, simple_test_template)


def test_model_with_empty_tokens_fail_validation() -> None:
    """Test the model has empty tokens fail validation."""
    template = Template("{test}", test=string(".*"))
    fsm_builder = FsmBuilder(FsmRegexCache())

    with pytest.raises(ValidityError):
        validate(fsm_builder, template)


def test_simple_model_has_no_collision(
    fsm_builder: FsmBuilder, simple_test_template: Template
) -> None:
    """Make sure the simple test model is valid."""
    validate_template_has_no_collision(fsm_builder, simple_test_template)


def test_separator_are_used_in_construction(fsm_builder: FsmBuilder) -> None:
    """Make sure separator are taken into consideration when checking collision."""
    template = Template(
        "start_{foo}_{bar}_end", foo=string(r"[a-zA-Z]+"), bar=string(r"\d+")
    )
    validate_template_has_no_collision(fsm_builder, template)


def test_success_on_complex_example() -> None:
    """Make sure a more complex regex template also works."""
    template = Template(
        "{foo}_{bar}", foo=string(r"[a-z][a-z_]+"), bar=string(r"[a-z]+")
    )
    fsm_builder = FsmBuilder(FsmRegexCache())
    validate(fsm_builder, template)


def test_failing_on_colliding_template() -> None:
    """Make sure a nonbijective model fails validation."""
    fsm_builder = FsmBuilder(FsmRegexCache())
    template = Template("start_{foo}_{bar}_end", foo=string(r".+"), bar=string(r"[^a]+"))
    with pytest.raises(ValidityError):
        validate(fsm_builder, template)


def test_failing_on_nested_template() -> None:
    """Make sure a collision is detected if regexes at two different depth collides."""
    fsm_builder = FsmBuilder(FsmRegexCache())
    template1 = Template("start_{foo}", foo=string(r".+"))
    template2 = Template("{t}_{bar}", t=template1, bar=string(r".+"))
    with pytest.raises(ValidityError):
        validate(fsm_builder, template2)


def test_empty_field_succeed_with_no_validation() -> None:
    """Make sure validation passes with no validation."""
    Template("{test}", test=string(".*"))


def test_collision_succeed_with_no_validation() -> None:
    """Make sure validation passes with no validation."""
    Template("start_{foo}_{bar}_end", foo=string(r".+"), bar=string(r"[^a]+"))


def test_reuse_leaves_ambiguity() -> None:
    """Reusing a field shall leave ambiguity if possible.

    When the reuse of a field is not taken into account, we may find a collision where
    it is not possible because the value of the field is fixed due to an earlier valid
    use.
    In this example, the first appearing of bar fixes its value and thus, {bar}_{test}
    cannot create a collision.
    """
    template = Template(
        "{bar}_{foo}_{bar}_{test}",
        foo=string(r"[a-zA-Z0-9]+"),
        bar=string(r"\w+"),
        test=string(r"\w+"),
    )
    fsm_builder = FsmBuilder(FsmRegexCache())
    validate(fsm_builder, template)


def test_collection_without_overlap_is_valid(fsm_builder: FsmBuilder) -> None:
    """Templates which never match the same string make a valid collection."""
    collection = TemplateCollection(
        Template("{a}_{b}", a=word, b=word),
        Template("{a}/{b}", a=word, b=word),
        Template("{name}", name=word),
        Template("v{number}", number=integer()),
    )
    validate_collection_has_no_overlap(fsm_builder, collection)


def test_collection_with_overlap_fails_validation(fsm_builder: FsmBuilder) -> None:
    """Templates matching the same strings fail, with the shortest one as example."""
    asset = string(r"[a-z][a-z_]*")
    collection = TemplateCollection(
        Template("{asset}_{task}.ma", asset=asset, task=word),
        Template("{asset}.ma", asset=asset),
    )
    message = "'{asset}_{task}.ma' and '{asset}.ma' both match 'a_a.ma'"
    with pytest.raises(ValidityError, match=re.escape(message)):
        validate_collection_has_no_overlap(fsm_builder, collection)


def test_collection_validation_reports_each_overlap(fsm_builder: FsmBuilder) -> None:
    """Each pair of templates which can match the same strings is reported."""
    collection = TemplateCollection(
        Template("{a}", a=string(r"[a-z]+")),
        Template("{b}", b=string(r"[0-9]+")),
        Template("{c}", c=string(r"[a-z0-9]+")),
    )
    with pytest.raises(ValidityError) as error:
        validate_collection_has_no_overlap(fsm_builder, collection)

    assert str(error.value) == (
        "Templates of the collection can match the same strings:\n"
        "'{a}' and '{c}' both match 'a'\n"
        "'{b}' and '{c}' both match '0'"
    )


def test_collection_validation_goes_through_templates(fsm_builder: FsmBuilder) -> None:
    """The templates which tokens reach are matched with their own fields."""
    collection = TemplateCollection(
        Template("{asset.folder}/{task}", asset=AssetModel, task=word),
        AssetModel.folder,
        Template("{a}/{b}/{c}", a=word, b=word, c=word),
    )
    message = "'{asset.folder}/{task}' and '{a}/{b}/{c}' both match 'a/a/a'"
    with pytest.raises(ValidityError, match=re.escape(message)):
        validate_collection_has_no_overlap(fsm_builder, collection)


def test_collection_separators_match_only_themselves(fsm_builder: FsmBuilder) -> None:
    """A separator matches its own chars, including the ones special in regexes."""
    collection = TemplateCollection(
        Template("{a}.{b}", a=word, b=word), Template("{a}x{b}", a=word, b=word)
    )
    validate_collection_has_no_overlap(fsm_builder, collection)


def test_collection_validation_matches_token_uses_apart(fsm_builder: FsmBuilder) -> None:
    """Each use of a token is matched as if it could match a different string.

    '{a}/{a}' never matches the same string as '{a}/x{a}', but the uses of its token
    could match 'a' and 'xa' apart.
    """
    collection = TemplateCollection(
        Template("{a}/{a}", a=word), Template("{a}/x{a}", a=word)
    )
    message = "'{a}/{a}' and '{a}/x{a}' both match 'a/xa'"
    with pytest.raises(ValidityError, match=re.escape(message)):
        validate_collection_has_no_overlap(fsm_builder, collection)

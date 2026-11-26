"""Tests for the chain related elements."""

from __future__ import annotations

import pytest

from regma.chain import Chain
from regma.chain import Reference
from regma.chain import RefSep
from regma.error import DefinitionError
from regma.field import FieldNode
from regma.field import StrField
from regma.template import TemplateNode


@pytest.fixture
def bound_field() -> FieldNode[str]:
    """Return bound field used for reference testing."""
    return FieldNode(StrField(".+"))


@pytest.fixture
def reference(bound_field: FieldNode[str]) -> Reference:
    """Return bound field used for reference testing."""
    return Reference("reference", bound_field)


def test_reference_init(bound_field: FieldNode[str]) -> None:
    """Test the reference object initialize properly."""
    reference = Reference("other", bound_field)
    assert reference.target is bound_field
    assert reference.path == "other"


def test_reference_regex(reference: Reference) -> None:
    """Reference shall return expected regex."""
    assert reference.to_regex() == ".+"


@pytest.fixture
def owner() -> TemplateNode:
    """Return the node of a template whose value holds the reference."""
    return TemplateNode("{reference}", reference=StrField(".+"))


def test_reference_format(reference: Reference, owner: TemplateNode) -> None:
    """Reference shall return expected format from the value of its owner."""
    assert reference.format({"reference": "value"}, owner) == "value"


def test_ref_sep_init(reference: Reference) -> None:
    """Test the RefSep object initialize properly."""
    ref_sep = RefSep(reference, "end")
    assert ref_sep.reference is reference
    assert ref_sep.suffix == "end"


@pytest.fixture
def ref_sep(reference: Reference) -> RefSep:
    """Create ref sep object for testing."""
    return RefSep(reference, "end")


def test_chain_init(ref_sep: RefSep) -> None:
    """Chain shall initialize as expected."""
    chain = Chain("test", [ref_sep])
    assert chain.start_prefix == "test"
    assert list(chain.iter_field_seps()) == [ref_sep]


@pytest.fixture
def chain(ref_sep: RefSep) -> Chain:
    """Return chain object for testing."""
    return Chain("start", [ref_sep])


def test_chain_regex(chain: Chain) -> None:
    """Chain shall return expected regex."""
    assert chain.to_regex() == r"start(?P<reference>.+)end"


def test_chain_use_back_reference(reference: Reference) -> None:
    """Test a chain construct the regex with a back name when reusing reference."""
    chain = Chain("start", [RefSep(reference, "end"), RefSep(reference, "end")])
    assert chain.to_regex() == r"start(?P<reference>.+)end(?P=reference)end"


@pytest.fixture
def nested_chain() -> Chain:
    """Return a chain referencing the same template node twice."""
    chain1 = TemplateNode(
        "{field1}_{field2}", field1=StrField(r".+"), field2=StrField(r"\w+")
    )
    return Chain.from_pattern("{chain1}/{chain1}", chain1=chain1)


def test_chain_use_back_reference_on_nested_nodes(nested_chain: Chain) -> None:
    """Test a chain uses back references on nested nodes."""
    assert nested_chain.to_regex() == (
        r"(?P<chain1>(?P<chain1__field1>.+)_(?P<chain1__field2>\w+))/(?P=chain1)"
    )


def test_chain_from_pattern_fails_with_no_attribute(bound_field: FieldNode[str]) -> None:
    """Test building a chain from pattern fails with no attribute."""
    with pytest.raises(DefinitionError):
        Chain.from_pattern("{}")

    with pytest.raises(DefinitionError):
        Chain.from_pattern("{field.}", field=bound_field)


def test_chain_from_pattern_fails_with_missing_attribute(
    bound_field: FieldNode[str],
) -> None:
    """Test building a chain from pattern fails with missing attribute."""
    with pytest.raises(DefinitionError):
        Chain.from_pattern("{missing}", field=bound_field)


def test_chain_from_pattern_fails_with_invalid_attribute(
    bound_field: FieldNode[str],
) -> None:
    """Test building a chain from pattern fails with invalid attribute."""
    with pytest.raises(DefinitionError):
        Chain.from_pattern("{field.test}", field=bound_field)


def test_chain_fails_on_missing_nested_node() -> None:
    """Test building a chain from pattern fails on missing nested node."""
    chain1 = TemplateNode("{field1}", field1=StrField(r".+"))

    with pytest.raises(DefinitionError):
        Chain.from_pattern("{chain1.field2}", chain1=chain1)


def test_chain_fails_through_nested_nodes() -> None:
    """Dotted tokens shall not go through nested nodes, even to their own nodes."""
    inner = TemplateNode("{test}", test=StrField(".+"))

    with pytest.raises(DefinitionError, match="'inner' has no 'test'"):
        Chain.from_pattern("{inner.test}", inner=inner)


def test_cannot_initialize_chain_with_invalid_fields() -> None:
    """A template with heading or trailing underscore is forbidden.

    We need to avoid this because it would otherwise
    """
    bound_field1 = FieldNode(StrField(r".+"))

    with pytest.raises(DefinitionError):
        Chain.from_pattern("{_field1}", _field1=bound_field1)

    with pytest.raises(DefinitionError):
        Chain.from_pattern("{field1_}", field1_=bound_field1)

    with pytest.raises(DefinitionError):
        Chain.from_pattern("{fie__ld1}", fie__ld1=bound_field1)


def test_chain_format(chain: Chain, owner: TemplateNode) -> None:
    """Chain shall return expected format."""
    assert chain.format({"reference": "test"}, owner) == "starttestend"

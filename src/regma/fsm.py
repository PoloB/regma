"""Module providing validation routines for regma templates."""

from __future__ import annotations

import collections
import dataclasses
import enum
import itertools
import sys
from typing import TYPE_CHECKING
from typing import Any
from typing import TypeVar

import greenery
from typing_extensions import Self  # noqa: UP035
from typing_extensions import override

from regma.chain import ChainVisitor
from regma.error import ValidityError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from regma.chain import Chain
    from regma.chain import NodeReference
    from regma.collection import TemplateCollection
    from regma.model import Model
    from regma.template import AbstractTemplate


def _left_reminder(fsm: greenery.Fsm) -> greenery.Fsm:
    """Return the left reminder of the given fsm.

    The left reminder are all the words constructed from an initial state of
    the fsm that are lead to an initial state of the fsm.

    For example, the fsm of the regex b*a is b*
    """
    alphabet = fsm.alphabet

    initial = frozenset(fsm.finals)

    # Find every possible way to reach the current state-set
    # using this symbol.
    def follow(
        current: frozenset[int], symbol: greenery.Charclass
    ) -> frozenset[greenery.fsm.StateType]:
        return frozenset(
            [
                prev
                for prev in fsm.map
                for state in current
                if fsm.map[prev][symbol] == state
            ]
        )

    # A state-set is final if the initial state is in it.
    def final(state: frozenset[int]) -> bool:
        return bool(fsm.finals.intersection(state))

    return greenery.fsm.crawl(alphabet, initial, final, follow).reduce()


def _right_reminder(fsm: greenery.Fsm) -> greenery.Fsm:
    """Return the right reminder of the given fsm.

    The right reminder are all the words constructed from a final state of
    the fsm that are still a word of the fsm.

    For example, the fsm of the regex ab* is b*
    """
    return _left_reminder(fsm).reversed()


def _trim_right_reminder(fsm: greenery.Fsm) -> greenery.Fsm:
    """Return the fsm that removes all the possible right reminders of the given fsm.

    For example, trimmed right reminder of abc* is ab.
    """
    alphabet = fsm.alphabet
    finals = fsm.finals

    # Define an ending state
    end_state = len(fsm.states)

    # Find every possible way to reach the current state-set
    # using this symbol.
    def follow(current: int, symbol: greenery.Charclass) -> int:
        if current in finals:
            return end_state
        if current == end_state:
            return end_state
        return fsm.map[current][symbol]

    # A state-set is final if the initial state is in it.
    def final(state: int) -> bool:
        return state in finals

    return greenery.fsm.crawl(alphabet, fsm.initial, final, follow).reduce()


def _trim_left_reminder(fsm: greenery.Fsm) -> greenery.Fsm:
    """Return the fsm that removes all the possible left reminders of the given fsm.

    For example, trimmed right reminder of a*bc is bc.
    """
    alphabet = fsm.alphabet

    initial_state = fsm.initial

    ending_state = frozenset([len(fsm.states)])

    # Find every possible way to reach the current state-set
    # using this symbol.
    def follow(
        current: frozenset[greenery.fsm.StateType], symbol: greenery.fsm.AlphaType
    ) -> frozenset[greenery.fsm.StateType]:

        if initial_state in current:
            return ending_state

        if current == ending_state:
            return ending_state

        return frozenset(
            [
                prev
                for prev in fsm.map
                for state in current
                if fsm.map[prev][symbol] == state
            ]
        )

    # A state-set is final if the initial state is in it.
    def final(state: frozenset[greenery.fsm.StateType]) -> bool:
        return fsm.initial in state

    return greenery.fsm.crawl(alphabet, frozenset(fsm.finals), final, follow).reduce()


def get_flat_charclass(charclass: greenery.Charclass) -> greenery.Charclass:
    """Return a random char from the given class."""
    if not charclass.negated:
        return charclass

    # Construct a flat charclass from negated
    minimum = 0
    maximum = sys.maxunicode

    if not charclass.ord_ranges:
        return greenery.Charclass(((chr(minimum), chr(maximum)),))

    # Assume the ranges are ordered
    ranges: list[tuple[str, str]] = []
    for char_range in charclass.ord_ranges:
        ranges.append((chr(minimum), chr(char_range[0] - 1)))
        minimum = char_range[1] + 1

    ranges.append((chr(charclass.ord_ranges[-1][1] + 1), chr(maximum)))

    return greenery.Charclass(tuple(ranges))


def _get_shortest_path(fsm: greenery.Fsm) -> list[greenery.Charclass]:

    visited = {fsm.initial}

    def _get_current_level_path(
        current_level: list[tuple[int, list[greenery.Charclass]]],
    ) -> list[greenery.Charclass]:
        next_level = []
        for state, path in current_level:
            if state in fsm.finals:
                return path
            syms_by_next_state: dict[int, list[greenery.Charclass]] = (
                collections.defaultdict(list)
            )
            identical_state = -1
            for sym, next_state in fsm.map[state].items():
                if next_state in visited and next_state != identical_state:
                    continue
                syms_by_next_state[next_state].append(sym)
                identical_state = next_state
                visited.add(next_state)
            for next_state, syms in syms_by_next_state.items():
                combined_charclass = greenery.Charclass()
                for sym in syms:
                    combined_charclass = combined_charclass.union(sym)
                next_level.append((next_state, [*path, combined_charclass]))
        return _get_current_level_path(next_level)

    return _get_current_level_path([(fsm.initial, [])])


def _generate_example(fsm: greenery.Fsm) -> str:
    """Generate an example of string accepted by the given fsm."""
    charclass_path = _get_shortest_path(fsm)
    return "".join(
        next(get_flat_charclass(char).get_chars(), "") for char in charclass_path
    )


@dataclasses.dataclass(frozen=True)
class FsmFieldNode:
    """A finite state machine object corresponding to a template field."""

    field_sep: NodeReference
    fsm: greenery.Fsm

    @property
    def path(self) -> str:
        """Return the path of the field reference."""
        return self.field_sep.path

    @property
    def separator(self) -> str:
        """Return the value of the separator."""
        return self.field_sep.suffix


@dataclasses.dataclass(frozen=True)
class TokenExample:
    """An example of a token."""

    node: FsmFieldNode
    example: str

    def get_display_string(self) -> str:
        """Return the string representation of the example."""
        return f"{self.node.path}={self.example}"


@dataclasses.dataclass(frozen=True)
class CollidingExample:
    """An example of colliding tokens."""

    combined_example: str
    option1: tuple[TokenExample, TokenExample]
    option2: tuple[TokenExample, TokenExample]

    def get_display_string(self) -> str:
        """Return the string representation of the example."""
        left1 = self.option1[0]
        right1 = self.option1[1]
        node1 = left1.node
        return (
            f"{{{node1.path}}}{node1.separator}{{{right1.node.path}}} "
            f"gives '{self.combined_example}' with both "
            f"({self.option1[0].get_display_string()}, "
            f"{self.option1[1].get_display_string()}) "
            f"and "
            f"({self.option2[0].get_display_string()}, "
            f"{self.option2[1].get_display_string()}) "
        )


@dataclasses.dataclass
class FsmFrontierDecomposition:
    """Decomposition of the frontier between two FSMs."""

    frontier: FsmFrontier
    suffix: greenery.Fsm
    prefix: greenery.Fsm
    intersection: greenery.Fsm

    def is_colliding(self) -> bool:
        """Return whether the two FSMs are colliding with each other."""
        return not self.intersection.empty()

    def generate_colliding_example(self) -> CollidingExample:
        """Generate a colliding example."""
        left = self.frontier.left
        right = self.frontier.right
        trim_prefix = _trim_right_reminder(left.fsm)
        trim_suffix = _trim_left_reminder(right.fsm)
        left_example1 = _generate_example(trim_prefix + self.intersection)
        right_example1 = _generate_example(trim_suffix)
        left_example2 = _generate_example(trim_prefix).removesuffix(left.separator)
        right_example2 = _generate_example(self.intersection + trim_suffix)

        return CollidingExample(
            left_example1 + right_example1,
            (
                TokenExample(
                    self.frontier.left, left_example1.removesuffix(left.separator)
                ),
                TokenExample(self.frontier.right, right_example1),
            ),
            (
                TokenExample(self.frontier.left, left_example2),
                TokenExample(self.frontier.right, right_example2),
            ),
        )


@dataclasses.dataclass(frozen=True)
class FsmFrontier:
    """Define a frontier between two FSMs."""

    left: FsmFieldNode
    right: FsmFieldNode

    def decompose(self) -> FsmFrontierDecomposition:
        """Decompose the FSM frontier."""
        fsm1_suffix = _right_reminder(self.left.fsm)
        fsm2_prefix = _left_reminder(self.right.fsm)
        intersection = fsm1_suffix.intersection(fsm2_prefix) - greenery.EPSILON
        return FsmFrontierDecomposition(self, fsm1_suffix, fsm2_prefix, intersection)


class CollisionResult:
    """Result of collision computation."""

    def __init__(self, token_decompositions: list[FsmFrontierDecomposition]) -> None:
        """Initialize a CollisionResult object."""
        self._token_decompositions = token_decompositions

    def has_collision(self) -> bool:
        """Return whether one or more collision exists."""
        # Check each decomposition
        return any(decomp.is_colliding() for decomp in self._token_decompositions)

    def get_colliding_frontiers(self) -> list[FsmFrontier]:
        """Return the list of frontiers colliding with each other."""
        return [
            decomp.frontier
            for decomp in self._token_decompositions
            if decomp.is_colliding()
        ]

    def generate_examples(self) -> Iterator[CollidingExample]:
        """Generate an example of a collision."""
        for decomp in self._token_decompositions:
            if decomp.is_colliding():
                yield decomp.generate_colliding_example()


class ReuseInspector(ChainVisitor[None]):
    """Builds the regex for the given chain."""

    def __init__(self) -> None:
        """Initialize the default regex builder."""
        self._seen_paths: set[str] = set()
        self._is_reused: dict[str, bool] = {}

    @override
    def walk(self, chain: Chain) -> None:
        for ref_sep in chain.iter_field_seps():
            if ref_sep.path in self._seen_paths:
                self._is_reused[ref_sep.path] = True
                continue

            self._seen_paths.add(ref_sep.path)
            self._is_reused[ref_sep.path] = False
            sub_chain = ref_sep.target.get_sub_chain(ref_sep.path)

            if sub_chain is not None:
                self.walk(sub_chain)

    def is_reused(self, path: str) -> bool:
        """Return whether the reference with the given path is reused."""
        return self._is_reused[path]


def compute_collision(chain: Chain, fsm_builder: FsmBuilder) -> CollisionResult:
    """Compute the collision within the fsm chain."""
    field_seps = list(chain.iter_field_seps())

    if not field_seps:
        return CollisionResult([])

    reuse_inspector = ReuseInspector()
    reuse_inspector.walk(chain)

    # Create frontiers between consecutive references, except next to a reference
    # used more than once
    frontier_nodes: list[tuple[FsmFieldNode, FsmFieldNode]] = []

    for k, left_field_sep in enumerate(field_seps[:-1]):
        right_field_sep = field_seps[k + 1]

        if reuse_inspector.is_reused(left_field_sep.path) or reuse_inspector.is_reused(
            right_field_sep.path
        ):
            continue

        # Compute the fsm of the field only to get better cache hits
        left_field_fsm = fsm_builder.build_fsm(left_field_sep.target.to_regex())
        left_sep_fsm = fsm_builder.build_fsm(left_field_sep.suffix)
        right_field_fsm = fsm_builder.build_fsm(right_field_sep.target.to_regex())
        right_sep_fsm = fsm_builder.build_fsm(right_field_sep.suffix)
        left_node = FsmFieldNode(left_field_sep, left_field_fsm + left_sep_fsm)
        right_node = FsmFieldNode(right_field_sep, right_field_fsm + right_sep_fsm)
        frontier_nodes.append((left_node, right_node))

    frontier_decompositions: list[FsmFrontierDecomposition] = []

    for fsm1, fsm2 in frontier_nodes:
        frontier_decompositions.append(FsmFrontier(fsm1, fsm2).decompose())

    return CollisionResult(frontier_decompositions)


class FsmRegexCache:
    """A cache of fsm for regex."""

    def __init__(self) -> None:
        """Initialize the cache."""
        self._fsm_by_regex: dict[str, greenery.Fsm] = {}

    def get_fsm(self, regex: str) -> greenery.Fsm | None:
        """Return the fsm for the given regex."""
        return self._fsm_by_regex.get(regex)

    def push_fsm(self, regex: str, fsm: greenery.Fsm) -> None:
        """Push the fsm for the given regex."""
        self._fsm_by_regex[regex] = fsm


class FsmBuilder:
    """Builder of FSM from regex.

    Has internal cache to avoid recomputing FSM from the same regex node multiple times.
    """

    def __init__(self, cache: FsmRegexCache) -> None:
        """Initialize a FSMNodeBuilder object."""
        self._cache = cache

    def build_fsm(self, regex: str) -> greenery.Fsm:
        """Build an FSM node from TemplateNode."""
        fsm = self._cache.get_fsm(regex)
        if fsm is not None:
            return fsm

        # Build the fsm
        fsm = greenery.parse(regex).to_fsm()
        self._cache.push_fsm(regex, fsm)
        return fsm


T_mod = TypeVar("T_mod", bound="Model")


def validate_template_has_no_collision(
    fsm_builder: FsmBuilder, template: AbstractTemplate[Any]
) -> None:
    """Raise ValidityError if template has collision."""
    collision = compute_collision(template.get_node().to_chain(), fsm_builder)
    if not collision.has_collision():
        return

    colliding_frontiers = collision.get_colliding_frontiers()

    token_pairs = ", ".join(
        [f"({f.left.path}, {f.right.path})" for f in colliding_frontiers]
    )

    examples = ", ".join(
        [example.get_display_string() for example in collision.generate_examples()]
    )

    error_message = (
        f"Template {template} has possible collision on following token pairs: "
        f"{token_pairs}. "
        f"Example strings: {examples}"
    )
    raise ValidityError(error_message)


def validate_template_has_no_empty_token(
    fsm_builder: FsmBuilder, template: AbstractTemplate[Any]
) -> None:
    """Validate the template model."""
    empty_fields: list[NodeReference] = []
    for field_sep in template.get_node().to_chain().iter_field_seps():
        field_fsm = fsm_builder.build_fsm(field_sep.target.to_regex())
        if field_fsm.initial in field_fsm.finals:
            empty_fields.append(field_sep)

    if not empty_fields:
        return

    paths = ", ".join([field.path for field in empty_fields])
    error_message = f"Template {template} has fields which can be empty: {paths}"
    raise ValidityError(error_message)


class FsmValidationFlag(enum.Flag):
    """Type of Finite state machine available validation."""

    EMPTY_TOKEN = enum.auto()
    COLLISION = enum.auto()

    @classmethod
    def all(cls) -> Self:
        """Return flags to request all validations."""
        result = cls(0)
        for member in cls:
            result |= member
        return result


def validate(
    fsm_builder: FsmBuilder,
    template: AbstractTemplate[Any],
    flags: FsmValidationFlag | None = None,
) -> None:
    """Validate the given template with respect to the given flags."""
    if not flags:
        flags = FsmValidationFlag.all()

    if flags & FsmValidationFlag.EMPTY_TOKEN:
        validate_template_has_no_empty_token(fsm_builder, template)

    if flags & FsmValidationFlag.COLLISION:
        validate_template_has_no_collision(fsm_builder, template)


def _get_chain_fsm(fsm_builder: FsmBuilder, chain: Chain) -> greenery.Fsm:
    """Return the automaton matching the strings of the chain.

    Each use of a token gets an automaton of its own, as if it could match another
    string than its other uses.
    """

    def iter_fsms(chain: Chain) -> Iterator[greenery.Fsm]:
        """Yield the automata matching in turn the chars and fields of the chain."""
        for char in chain.start_prefix:
            yield greenery.fsm.from_charclass(greenery.Charclass(char))

        for reference in chain.iter_field_seps():
            sub_chain = reference.target.to_chain()
            if sub_chain is None:
                yield fsm_builder.build_fsm(reference.target.to_regex())
            else:
                yield from iter_fsms(sub_chain)

            for char in reference.suffix:
                yield greenery.fsm.from_charclass(greenery.Charclass(char))

    return greenery.Fsm.concatenate(*iter_fsms(chain))


def validate_collection_has_no_overlap(
    fsm_builder: FsmBuilder, collection: TemplateCollection
) -> None:
    """Raise ValidityError if two templates of the collection can match the same string.

    The automata of each pair of templates are intersected, the shortest string of the
    intersection being given as example. A token used more than once in a template is
    matched as if each use could match a different string, so templates are also
    reported when they could only match the same string that way.
    """
    fsm_by_node = {
        template.get_node(): _get_chain_fsm(fsm_builder, template.get_node().to_chain())
        for template in collection
    }
    overlaps: list[str] = []
    for (left, left_fsm), (right, right_fsm) in itertools.combinations(
        fsm_by_node.items(), 2
    ):
        intersection = left_fsm.intersection(right_fsm)
        if not intersection.empty():
            overlaps.append(
                f"{left.get_pattern()!r} and {right.get_pattern()!r} both match "
                f"{_generate_example(intersection)!r}"
            )

    if overlaps:
        msg = "\n".join(
            ["Templates of the collection can match the same strings:", *overlaps]
        )
        raise ValidityError(msg)

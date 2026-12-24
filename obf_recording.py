"""How a dataset was recorded: its channels' light paths as one, and what the microscope did.

A STEDYCON says how its lasers and detectors took turns while it scanned: after every pixel or
after every line, with which of them on in which step. That is the order of the blocks here:

    by the pixel    planes > lines > accumulations > pixels > steps in turn > detectors
    by the line     planes > lines > steps in turn > accumulations > pixels > detectors

Every other OBF file has only its OME record. There the time of each plane says whether one dye
was scanned after the other, and where it does not, nobody knows (UNKNOWN).

What every step had alike is held around it all, with where the stage was; the lasers of one step
are held around that one. Pulses are a loop in the pixel: when each laser fired in it, and when
the gate of a detector was open, counted from the trigger.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

import numpy as np
from mikro.api.schema import (
    ClaimInput,
    ClaimKind,
    Combination,
    DetectorMode,
    HoldInput,
    HoldRole,
    LightPathInstrumentInput,
    ListValueInput,
    ReadInput,
    SliceInput,
)

from light_path import ABBERIOR, DEPLETION, Optics, light_of
from ome_metadata import notes_of, to_micrometer, unit_symbol
from recorded import (
    IN_TURN,
    MAX_LISTED,
    SUM,
    TOGETHER,
    UNKNOWN,
    Block,
    Do,
    Light,
    Set,
    Value,
    along,
    around,
    combine,
    constant,
    grouped,
    instrument,
    kinds_of,
    linear,
    listed,
    merged,
    over,
    repeated,
    seconds,
    settings,
    share,
    steady,
    timed,
    word,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Recorded:
    """What `create_array_dataset` takes of how a dataset came to be."""

    recorded_with: LightPathInstrumentInput | None = None
    recording: Block | None = None
    started_at: datetime.datetime | None = None
    ended_at: datetime.datetime | None = None
    stated: tuple[ClaimInput, ...] | None = None


@dataclass(frozen=True)
class Source:
    """What one detector made: channels of the dataset, next to each other.

    One, but for a phasor's two parts and for the samples of a packed pixel.
    """

    channels: range
    optics: Optics
    ome: Any | None = None
    image: Any | None = None
    #: Which channel of `image` it is.
    local: int = 0


@dataclass(frozen=True)
class Scanned:
    """The dataset's axes as they were scanned, by the names they have there."""

    #: What a plane is one position of, the slowest first.
    outer: tuple[str, ...]
    line: str
    pixel: str
    #: What the image's T and Z are here; None where the dataset has no such axis.
    of_t: str | None = None
    of_z: str | None = None
    #: The arrival time of each photon after its pulse: made by the detector, not scanned.
    microtime: str | None = None
    #: How long one bin of it is, in seconds.
    bin: float | None = None


def scanned_axes(
    order: Sequence[str],
    dims: Sequence[str],
    microtime: str | None = None,
    bin_: float | None = None,
) -> Scanned:
    """The axes of a stack, which stores what it scanned slowest first.

    ``order``: the stack's own dims; ``dims``: the dataset's, where a mosaic's T is ``tile``.
    """
    renamed = {"t": "tile"} if "tile" in dims and "t" not in dims else {}
    spelled = {dim.lower(): dim for dim in dims}
    names = [spelled.get(renamed.get(str(d).lower(), str(d).lower())) for d in order]
    kept = [name for name in names if name not in (None, "c", microtime)]
    *outer, line, pixel = kept
    of_t = next((name for name in ("t", "tile") if name in outer), None)
    return Scanned(
        tuple(outer), line, pixel, of_t, "z" if "z" in outer else None, microtime, bin_
    )


# ---- When ----

_SECONDS = {"s": 1.0, "ms": 1e-3, "µs": 1e-6, "us": 1e-6, "ns": 1e-9, "min": 60.0, "h": 3600.0}


def _time(value: Any, unit: Any) -> float | None:
    """An OME time in seconds, which is also what it is in when it has no unit."""
    factor = _SECONDS.get(unit_symbol(unit) or "s")
    return None if value is None or factor is None else float(value) * factor


def _planes(image: Any | None, local: int, tile: int | None) -> list[Any]:
    """The planes of one channel, or of one tile of it."""
    pixels = getattr(image, "pixels", None)
    return [
        plane
        for plane in getattr(pixels, "planes", None) or ()
        if int(getattr(plane, "the_c", 0) or 0) == local
        and (tile is None or int(getattr(plane, "the_t", 0) or 0) == tile)
    ]


def _over_planes(
    values: Sequence[tuple[Any, float | None]], scanned: Scanned, sizes: Mapping[str, int]
) -> np.ndarray | None:
    """One number per plane, over the axes a plane is one position of; None where the record
    does not number them by these axes. What it leaves out is NaN."""
    if set(scanned.outer) - {scanned.of_t, scanned.of_z}:
        return None
    out = np.full([sizes[axis] for axis in scanned.outer], np.nan)
    for plane, value in values:
        at = {scanned.of_t: plane.the_t or 0, scanned.of_z: plane.the_z or 0}
        index = tuple(int(at[axis]) for axis in scanned.outer)
        if value is None or any(i >= n for i, n in zip(index, out.shape, strict=True)):
            continue
        if np.isnan(out[index]):
            out[index] = value
    return out


@dataclass(frozen=True)
class Times:
    """When each plane of each source began."""

    started_at: datetime.datetime | None = None
    #: Seconds from the first, over the outer axes and then the sources. None: not all known.
    starts: np.ndarray | None = None


def times_of(
    sources: Sequence[Source], scanned: Scanned, sizes: Mapping[str, int], tile: int | None
) -> Times:
    """When everything began: the image's date, and `DeltaT` of each plane after it. A date
    without a zone is not said, as nobody knows which."""
    dates = [getattr(source.image, "acquisition_date", None) for source in sources]
    known = [date for date in dates if date is not None and date.tzinfo is not None]
    first = min(known, default=None)
    planes = []
    for source, date in zip(sources, dates, strict=True):
        values = [
            (plane, _time(plane.delta_t, plane.delta_t_unit))
            for plane in _planes(source.image, source.local, tile)
        ]
        since = _over_planes(values, scanned, sizes)
        if since is None or len(known) not in (0, len(sources)):
            return Times(first)
        if np.isnan(since).all() and first is not None:
            since = np.zeros_like(since)  # it began with its image, as far as anyone knows
        planes.append(since + ((date - first).total_seconds() if first else 0.0))
    starts = np.stack(planes, axis=-1)
    if np.isnan(starts).any():
        return Times(first)
    begun = float(starts.min())
    if first is not None:
        first += datetime.timedelta(seconds=begun)
    return Times(first, starts - begun)


def _ended(sources: Sequence[Source], started: datetime.datetime | None) -> Any:
    """When the last of it was over, where Imspector wrote that down."""
    said = [
        datetime.datetime.fromisoformat(note["text"])
        for source in sources
        for note in notes_of(
            source.ome, source.image, f"{ABBERIOR}image/extension", "acquisition_end_date"
        )
        if note["text"]
    ]
    ended = max((date for date in said if date.tzinfo is not None), default=None)
    return None if ended is None or (started and ended < started) else ended


# ---- Where ----


def _follows(values: np.ndarray, axes: Sequence[str]) -> Value:
    """Micrometers over these axes: one where it stayed, a line where it moved evenly along
    one, else a list. None where a position is missing, or there are too many for a list."""
    if np.isnan(values).any():
        return None
    axes = list(axes)
    for axis in list(axes):
        if np.ptp(values, axis=axes.index(axis)).max(initial=0) <= 1e-6:
            values = values.take(0, axis=axes.index(axis))
            axes.remove(axis)
    if not axes:
        return constant(f"{float(values):.9g} um")
    if len(axes) == 1:
        steps = np.diff(values)
        if len(steps) > 1 and np.ptp(steps) <= 1e-3 * abs(np.median(steps)):
            step = (values[-1] - values[0]) / len(steps)
            return linear(axes[0], f"{values[0]:.9g} um", f"{step:.9g} um")
        if values.size <= MAX_LISTED:
            return along(axes[0], values.tolist(), "um")
    elif values.size <= MAX_LISTED:
        return ListValueInput(
            axes=tuple(axes), numbers=tuple(round(float(v), 9) for v in values.flat), unit="um"
        )
    logger.warning("%s stage positions are too many to list", values.size)
    return None


def _stage(
    source: Source, scanned: Scanned, sizes: Mapping[str, int], tile: int | None
) -> dict[str, Value]:
    """Where the stage was for each plane, as the OME record has it."""
    planes = _planes(source.image, source.local, tile)
    out = {}
    for axis in "xyz":
        values = [
            (
                plane,
                to_micrometer(
                    getattr(plane, f"position_{axis}"), getattr(plane, f"position_{axis}_unit")
                ),
            )
            for plane in planes
        ]
        over_all = _over_planes(values, scanned, sizes)
        value = None if over_all is None else _follows(over_all, scanned.outer)
        said = {at for _, at in values}
        if value is None and len(said) == 1 and None not in said:
            value = constant(f"{said.pop():.9g} um")  # the same for every plane it names
        if value is not None:
            out[axis] = value
    return out


# ---- What the file states without a part that would show it ----


def _exposures(source: Source, tile: int | None) -> float | None:
    """How long a plane took, where all took the same."""
    said = {
        _time(plane.exposure_time, plane.exposure_time_unit)
        for plane in _planes(source.image, source.local, tile)
    }
    return said.pop() if len(said) == 1 else None


def _claims(
    sources: Sequence[Source], total: int, exposures: Sequence[float | None]
) -> tuple[ClaimInput, ...] | None:
    """The wavelengths and times the file states of a channel, by name. An excitation the
    channel's own laser shows is not said a second time."""
    said: dict[str, tuple[str, list[float | None]]] = {}
    for source, exposure in zip(sources, exposures, strict=True):
        optics = source.optics
        shown = optics.excites is not None and any(
            beam.wavelength and abs(beam.wavelength - optics.excites) < 5e-10
            for beam in optics.beams
        )
        for name, value, unit in (
            ("Emission wavelength", optics.emits, "nm"),
            ("Excitation wavelength", None if shown else optics.excites, "nm"),
            ("Fluorescence peak of the dye", optics.dye_peak, "nm"),
            ("Exposure time", exposure, "s"),
        ):
            if not value:
                continue
            _, values = said.setdefault(name, (unit, [None] * total))
            for channel in source.channels:
                values[channel] = value * 1e9 if unit == "nm" else value
    return (
        tuple(
            ClaimInput(kind=ClaimKind.OTHER, name=name, value=along("c", values, unit))
            for name, (unit, values) in said.items()
        )
        or None
    )


# ---- What was on, one step after the other ----


@dataclass
class Step:
    """The sources that were read at once, and what was set for them."""

    sources: list[int]
    set: Set
    #: The lasers that pulsed: laser → when its pulse came, how long it was, and what for.
    pulses: dict[str, HoldInput] = field(default_factory=dict)


def _step(
    members: list[int],
    number: int | None,
    sources: Sequence[Source],
    lights: Sequence[Light],
    kinds: Mapping[str, str],
) -> Step:
    """These sources together. ``number``: which multiplex step it was, where the lasers of one
    are told from those of another."""
    held: list[Set] = []
    beams = []
    for n in members:
        optics, light = sources[n].optics, lights[n]
        apart = {light.detector, *(beam.id for beam in optics.beams)}
        held.append({part: own for part, own in light.set.items() if part not in apart})
        beams += [
            beam
            for beam in optics.beams
            if number is None or beam.steps is None or number in beam.steps
        ]
    lit = [
        {
            beam.id: {}
            if beam.intensity is None
            else {"intensity": constant(round(min(beam.intensity, 1.0), 9))}
        }
        for beam in beams
    ]
    pulses = {
        beam.id: HoldInput(
            settings=settings({beam.id: {}}, kinds),
            at=constant(seconds(beam.delay)),
            duration=constant(seconds(beam.width)),
            role=HoldRole.DEPLETION if beam.role == DEPLETION else None,
        )
        for beam in beams
        if beam.width
    }
    return Step(members, merged([*lit, *held]), pulses)


def _in_turn(times: Times, outer: Sequence[str]) -> tuple[list[list[int]], Any, int]:
    """The sources by when each began: those that did so at once, in what order they were, and
    how many of the slow axes ran around them all."""
    starts = times.starts
    everyone = range(starts.shape[-1]) if starts is not None else ()
    first = starts.reshape(-1, starts.shape[-1]).min(axis=0) if starts is not None else None
    if first is None or np.ptp(first) == 0:
        return [], UNKNOWN, len(outer)
    groups = [[n for n in everyone if first[n] == at] for at in sorted(set(first))]
    for depth in range(len(outer) + 1):
        turns = starts.reshape(*starts.shape[:depth], -1, starts.shape[-1])
        spans = [
            (turns[..., group].min(axis=(-2, -1)), turns[..., group].max(axis=(-2, -1)))
            for group in groups
        ]
        if all((a[1] < b[0]).all() for a, b in pairwise(spans)):
            planes = starts.shape[depth:-1]
            if np.prod(planes) > 1 and all((low == high).all() for low, high in spans):
                return groups, UNKNOWN, depth  # only the first plane has a time
            return groups, IN_TURN, depth
    return groups, UNKNOWN, len(outer)


# ---- The recording ----


@dataclass(frozen=True)
class _Builder:
    """Puts the blocks of one recording together."""

    sources: Sequence[Source]
    lights: Sequence[Light]
    kinds: Mapping[str, str]
    scanned: Scanned
    exposures: Sequence[float | None]
    #: The channels are the samples of one pixel.
    packed: bool
    #: Whether a pixel was read after the other.
    pointwise: bool

    def shot(self, step: Step) -> list[Block]:
        """What happened in one pixel (or one picture): what was read throughout, and what
        within every pulse."""
        gives = () if self.pointwise else (self.scanned.line, self.scanned.pixel)
        if self.scanned.microtime:
            gives = (*gives, self.scanned.microtime)
        if self.packed:
            gives = ("c", *gives)
        throughout: list[Block] = []
        counted: list[Block] = []
        for n in step.sources:
            optics, light, channels = (
                self.sources[n].optics,
                self.lights[n],
                self.sources[n].channels,
            )
            own = dict(light.set.get(light.detector, {})) if light.detector else {}
            if light.detector and self.scanned.microtime and self.scanned.bin:
                own["time_resolution"] = constant(seconds(self.scanned.bin))
            if light.detector and self.scanned.microtime:
                own["mode"] = word(DetectorMode.COUNTING.value)  # it timed them one by one
            timed_ = optics.gate is not None or self.scanned.microtime is not None
            start, lasted = optics.gate or (None, None)
            if not timed_:
                lasted = optics.dwell if self.pointwise else self.exposures[n]
            read = ReadInput(
                part=light.detector,
                gives=gives or None,
                into=None
                if self.packed
                else (SliceInput(axis="c", start=channels.start, stop=channels.stop),),
                settings=settings({light.detector: own}, self.kinds) or None
                if light.detector
                else None,
                at=constant(seconds(start)),
                duration=constant(seconds(lasted)),
            )
            (counted if timed_ else throughout).append(read)
        within = [*step.pulses.values(), *counted]
        if within:
            combined = self.added(step) if counted else None
            throughout.append(repeated("pulse", None, within, TOGETHER, combined=combined))
        return throughout

    def added(self, step: Step) -> Combination | None:
        """Photons of all pulses are added up; not in a phasor, which is calculated from them."""
        single = all(len(self.sources[n].channels) == 1 for n in step.sources)
        return SUM if single or self.packed else None

    def dwell(self, step: Step) -> Value:
        return constant(seconds(self.sources[step.sources[0]].optics.dwell))

    def counts(self, step: Step) -> bool:
        """Whether a detector counted at a time within every pulse only: the pixel's own time is
        then not that of its read."""
        return self.scanned.microtime is not None or any(
            self.sources[n].optics.gate is not None for n in step.sources
        )

    def pixels(self, step: Step, do: Do | None = None) -> Block:
        """A line, as often as it was accumulated, of one step or of these in turn."""
        if do is None:
            every = self.dwell(step) if self.counts(step) else None
            block = over([self.scanned.pixel], self.shot(step), TOGETHER, every=every)
        else:
            block = over([self.scanned.pixel], do, IN_TURN)
        times = self.sources[step.sources[0]].optics.accumulations
        return repeated("line accumulation", times, block, combined=SUM) if times else block

    def alone(self, step: Step) -> Block:
        """A plane of one step."""
        if not self.pointwise:
            return grouped(self.shot(step), TOGETHER)
        return over([self.scanned.line], self.pixels(step))


def _told_apart(axes: Sequence[str], starts: np.ndarray | None) -> tuple[int, Any]:
    """How many of these axes, which are the last of ``starts``, it dates one by one: a file
    that dates only its timepoints gives every plane of one the same time."""
    known = len(axes) if starts is not None else 0
    while known and np.ptp(starts, axis=-1).max() == 0:
        starts = starts.take(0, axis=-1)
        known -= 1
    return known, starts if known else None


def _loops(axes: Sequence[str], starts: np.ndarray | None, do: Do, how: Any) -> Block:
    """Loops over these axes with when each turn began."""
    known, starts = _told_apart(axes, starts)
    if known == len(axes):
        return timed(axes, starts, do, how)
    return timed(axes[:known], starts, over(axes[known:], do, how))


def _by_itself(times: Times, step: Step, depth: int, axes: Sequence[str], do: Block) -> Block:
    """A step's own way through these axes, and when it got to each plane from its start."""
    turns = None
    if times.starts is not None:
        own = times.starts[..., step.sources].min(axis=-1)
        turns = own.reshape(-1, *own.shape[depth:])
        first = turns.reshape(len(turns), -1).min(axis=1)
        turns = turns - first.reshape(-1, *[1] * len(axes))
    known, turns = _told_apart(axes, turns)
    starts = steady(turns, axes[:known]) if known else None
    return over(axes[:known], over(axes[known:], do), starts=starts)


def _ats(times: Times, steps: Sequence[Step], axes: Sequence[str]) -> list[Value]:
    """When each step began, from the start of the turn it is a part of."""
    starts = times.starts
    if starts is None or len(steps) == 1 or np.ptp(starts, axis=-1).max() == 0:
        return [None] * len(steps)
    depth = len(axes)
    first = starts.reshape(*starts.shape[:depth], -1).min(axis=-1)
    return [
        listed(
            starts[..., step.sources].reshape(*starts.shape[:depth], -1).min(axis=-1) - first,
            axes,
            within=1e-3,
        )
        for step in steps
    ]


def recorded(
    sources: Sequence[Source],
    scanned: Scanned,
    sizes: Mapping[str, int],
    *,
    tile: int | None = None,
    packed: bool = False,
) -> Recorded:
    """How a dataset was recorded, or the one ``tile`` of a mosaic it is.

    ``sizes``: of the dataset's axes. ``packed``: its channels are the samples of one pixel.
    """
    times = times_of(sources, scanned, sizes, tile)
    ended = _ended(sources, times.started_at) if tile is None else None
    pointwise = any(source.optics.scanned for source in sources)
    exposures = [_exposures(source, tile) for source in sources]
    stated = _claims(sources, sizes["c"], exposures if pointwise else [None] * len(sources))

    path, lights = combine([light_of(source.optics) for source in sources])
    kinds = kinds_of(path)
    where: Set = {"stage": _stage(sources[0], scanned, sizes, tile)}
    if len(path.elements) == 1 and not (
        where["stage"] or scanned.outer or any(source.optics.sample for source in sources)
    ):
        return Recorded(started_at=times.started_at, ended_at=ended, stated=stated)

    numbers = sorted(set().union(*(source.optics.steps or () for source in sources)))
    turns = next((source.optics.turns for source in sources if source.optics.turns), None)
    everyone = list(range(len(sources)))
    depth = len(scanned.outer)
    if numbers:
        groups = [
            [n for n in everyone if (on := sources[n].optics.steps) is None or number in on]
            for number in numbers
        ]
        order = IN_TURN if turns in ("pixel", "line", "frame") else UNKNOWN
    else:
        groups, order, depth = _in_turn(times, scanned.outer)
        if not groups:
            groups = [[n] for n in everyone]
        numbers = [None] * len(groups)
    steps = [
        _step(group, number, sources, lights, kinds)
        for group, number in zip(groups, numbers, strict=True)
    ]
    common, own = share([step.set for step in steps])
    build = _Builder(sources, lights, kinds, scanned, exposures, packed, pointwise)

    def held(blocks: Sequence[Block], ats: Sequence[Value]) -> list[Block]:
        return [
            around(set_, kinds, block, at=at)
            for set_, block, at in zip(own, blocks, ats, strict=True)
        ]

    unsaid = [None] * len(steps)
    inner = scanned.outer[depth:]
    if len(steps) > 1 and pointwise and turns == "pixel":
        spots = [
            around(
                set_,
                kinds,
                build.shot(step),
                TOGETHER,
                duration=build.dwell(step) if settings(set_, kinds) else None,
            )
            for set_, step in zip(own, steps, strict=True)
        ]
        do, order = [over([scanned.line], build.pixels(steps[0], spots))], None
    elif len(steps) > 1 and pointwise and turns == "line":
        lines = held([build.pixels(step) for step in steps], unsaid)
        do, order = [over([scanned.line], lines, IN_TURN)], None
    else:
        planes = [
            _by_itself(times, step, depth, inner, build.alone(step))
            for step in steps
        ]
        do = held(planes, _ats(times, steps, scanned.outer[:depth]))

    if depth:
        starts = times.starts
        if starts is not None:
            starts = starts.reshape(*starts.shape[:depth], -1).min(axis=-1)
        do, order = _loops(scanned.outer[:depth], starts, do, order), None
    return Recorded(
        instrument(path),
        around(merged([common, where]), kinds, do, order),
        times.started_at,
        ended,
        stated,
    )

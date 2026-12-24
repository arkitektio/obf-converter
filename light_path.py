"""What one channel's light went through, from the OME record and STEDYCON's own JSON.

Two readers fill one :class:`Optics`; :func:`light_of` makes the channel's light path from it.
Only what a file states becomes an element: neither program records its dichroics, so there is
none.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mikro.api.schema import (
    FilterNominalInput,
    LightRole,
    ObjectiveNominalInput,
    PartScope,
    PathDetectorInput,
    PathFilterInput,
    PathLampInput,
    PathLaserInput,
    PathObjectiveInput,
    PathPinholeInput,
    PathSampleInput,
    PathScannerInput,
    PathStageInput,
    SourceNominalInput,
    SpectrumInput,
)

from ome_metadata import (
    channel_sources,
    find_detector,
    find_objective,
    notes_of,
    qty,
    resolve_filters,
    text,
    to_micrometer,
)
from recorded import Light, PathBuilder, identifier, seconds, slug
from stedycon import Scan, serial_number, steps_of

EXCITATION, DEPLETION, EMISSION = (
    LightRole.EXCITATION,
    LightRole.DEPLETION,
    LightRole.EMISSION,
)

ABBERIOR = "abberior-instruments.com/ome/"


def metres(value: float | None, unit: str = "um") -> str | None:
    """A length in metres, spelled in ``unit``."""
    factor = {"um": 1e6, "nm": 1e9}[unit]
    return None if value is None else f"{value * factor:.9g} {unit}"


def _metres(value: Any, unit: Any) -> float | None:
    micrometers = to_micrometer(value, unit)
    return None if micrometers is None else micrometers * 1e-6


@dataclass
class Beam:
    """One light source as it was on for a channel."""

    wavelength: float | None = None
    role: LightRole = EXCITATION
    intensity: float | None = None
    #: Its pulse: when it came, counted from the trigger, and how long it was.
    delay: float | None = None
    width: float | None = None
    #: The multiplex steps it was on in; None: in all of them.
    steps: frozenset[int] | None = None
    lamp: str | None = None  # a lamp's type; None: a laser
    name: str | None = None  # what the file calls it, which tells it apart without a wavelength

    @property
    def line(self) -> str | None:
        return f"{self.wavelength * 1e9:.6g}" if self.wavelength else None

    @property
    def id(self) -> str:
        """The part it is. Two beams of one line are the same laser, set twice."""
        return slug(f"{'lamp' if self.lamp else 'laser'}-{self.line or self.name or ''}")


@dataclass
class Optics:
    """What a file says of one channel's light. Lengths in metres, times in seconds."""

    serial: str | None = None
    beams: list[Beam] = field(default_factory=list)
    photons: int | None = None
    scanned: bool = False
    #: The multiplex steps the channel was read in; None: in all of them, or there are none.
    steps: frozenset[int] | None = None
    #: After what the steps took turns: see `stedycon.Scan.turns`.
    turns: str | None = None
    dwell: float | None = None
    accumulations: int | None = None
    bidirectional: bool | None = None
    objective: str | None = None
    magnification: float | None = None
    aperture: float | None = None
    immersion: str | None = None
    working_distance: float | None = None
    medium: str | None = None
    sample: dict[str, Any] = field(default_factory=dict)
    pinhole: float | None = None
    bands: list[tuple[float, float]] = field(default_factory=list)
    tuned: bool = False  # the band was set, not bought
    detector: str | None = None  # what tells it from the others
    detector_label: str | None = None
    detector_type: str | None = None
    gain: float | None = None
    offset: float | None = None
    voltage: str | None = None
    gate: tuple[float | None, float | None] | None = None  # delay, width
    dead_time: float | None = None
    excites: float | None = None
    emits: float | None = None
    #: Where the dye is brightest: a property of the dye, not of the channel.
    dye_peak: float | None = None


def light_of(optics: Optics) -> Light:
    """The channel's light: sources → scanner → objective → sample, and back through the
    objective, the scanner, the pinhole and the emission filter to the detector, as far as the
    file names them."""
    path = PathBuilder()
    medium = optics.medium
    scanner = objective = None
    if optics.scanned:
        scanner = path.add(
            PathScannerInput(id="scanner"), bidirectional=optics.bidirectional
        )
    if optics.objective or optics.magnification or optics.aperture:
        objective = path.add(
            PathObjectiveInput(
                id="objective",
                label=optics.objective,
                nominal=ObjectiveNominalInput(
                    magnification=optics.magnification,
                    numerical_aperture=optics.aperture,
                    immersion=optics.immersion,
                    working_distance=metres(optics.working_distance),
                ),
            )
        )
    stage = path.add(PathStageInput(id="stage", holds=PathSampleInput(id="sample")))
    if optics.sample:
        path.set["sample"] = optics.sample

    for beam in optics.beams:
        if beam.id not in path.set:
            nominal = SourceNominalInput(
                wavelength=beam.line and f"{beam.line} nm", lamp_type=beam.lamp
            )
            source = PathLampInput if beam.lamp else PathLaserInput
            # How it was set is a step's to say: it may be set otherwise in the next.
            path.add(
                source(
                    id=beam.id,
                    label=None if beam.wavelength else beam.name,
                    nominal=nominal if beam.wavelength or beam.lamp else None,
                )
            )
        path.way(
            [beam.id, scanner, objective, stage],
            beam.role,
            medium=medium,
            photons=optics.photons if beam.role == EXCITATION else None,
        )

    back = [stage, objective]
    if optics.pinhole:
        # A pinhole that stands still sees a scanned spot only behind the scanner.
        back.append(scanner)
        back.append(
            path.add(PathPinholeInput(id="pinhole"), diameter=metres(optics.pinhole))
        )
    reader = slug(optics.detector) or "detector" if optics.detector else None
    if optics.bands:
        name = f"{reader}-band" if reader else "emission-filter"
        [(low, high), *more] = optics.bands
        if optics.tuned and not more:
            back.append(
                path.add(
                    PathFilterInput(id=name),
                    band_min=metres(low, "nm"),
                    band_max=metres(high, "nm"),
                )
            )
        else:
            bands = tuple(
                SpectrumInput(min=metres(low, "nm"), max=metres(high, "nm"))
                for low, high in optics.bands
            )
            back.append(
                path.add(PathFilterInput(id=name, nominal=FilterNominalInput(bands=bands)))
            )
    if reader:
        kind = (optics.detector_type or "").lower()
        back.append(
            path.add(
                PathDetectorInput(
                    id=reader,
                    label=optics.detector_label,
                    behaviour=f"abberior/{kind}" if kind else None,
                ),
                gain=optics.gain,
                offset=optics.offset,
                voltage=optics.voltage,
                dead_time=seconds(optics.dead_time),
            )
        )
    if len(back) > 2:  # it is known to have gone somewhere
        path.way(back, EMISSION, medium=medium)
    return path.light(reader, identifier(PartScope.UNIT, optics.serial))


# ---- The OME record ----


def from_ome(
    ome: Any | None, image: Any | None, channel: Any | None, instrument: Any | None
) -> Optics:
    """What the OME record says, with Abberior's extensions of it."""
    optics = Optics()
    if image is not None:
        optics.sample = _sample(getattr(image, "imaging_environment", None))
        settings = getattr(image, "objective_settings", None)
        optics.medium = text(getattr(settings, "medium", None))
    if channel is None:
        return optics

    optics.excites = _metres(
        channel.excitation_wavelength, channel.excitation_wavelength_unit
    )
    optics.emits = _metres(channel.emission_wavelength, channel.emission_wavelength_unit)
    optics.pinhole = _metres(channel.pinhole_size, channel.pinhole_size_unit)
    mode = text(channel.acquisition_mode) or ""
    optics.scanned = mode.startswith("LaserScanning") or mode == "STED"
    accumulated = notes_of(ome, channel, f"{ABBERIOR}channel/extension", "line")
    if accumulated and "accumulation" in accumulated[0]:
        optics.accumulations = int(accumulated[0]["accumulation"])
    if instrument is None:
        return optics

    optics.serial = serial_number(
        {"serialNumber": getattr(instrument.microscope, "serial_number", None)}
    )
    for source in channel_sources(instrument, channel):
        settings = channel.light_source_settings
        attenuation = getattr(settings, "attenuation", None)
        optics.beams.append(
            Beam(
                wavelength=_metres(
                    getattr(source, "wavelength", None),
                    getattr(source, "wavelength_unit", None),
                ),
                # OME's attenuation is what is taken away.
                intensity=None if attenuation is None else round(1 - attenuation, 6),
                lamp=None
                if type(source).__name__ == "Laser"
                else text(getattr(source, "type", None)) or type(source).__name__,
                name=text(source.model) or text(source.id),
            )
        )
    objective = find_objective(instrument, image)
    if objective is not None:
        other = notes_of(ome, objective, f"{ABBERIOR}objective/extension", "extension")
        optics.objective = text(objective.model)
        optics.magnification = (
            objective.nominal_magnification or objective.calibrated_magnification
        )
        optics.aperture = objective.lens_na
        optics.immersion = next(
            (note["other_immersion"] for note in other if "other_immersion" in note),
            text(objective.immersion),
        )
        optics.working_distance = _metres(
            objective.working_distance, objective.working_distance_unit
        )

    ways = getattr(channel, "light_path", None)
    tuned = notes_of(ome, ways, f"{ABBERIOR}light_path/extension", "TransmittanceRange")
    if tuned:
        optics.tuned = True
        optics.bands = [
            (float(note["CutIn"]), float(note["CutOut"]))
            for note in tuned
            if note.get("CutInUnit") == note.get("CutOutUnit") == "m"
        ]
    else:
        ranges = [
            f.transmittance_range
            for f in resolve_filters(instrument, getattr(ways, "emission_filters", []))
            if f.transmittance_range is not None
        ]
        ends = [
            (_metres(r.cut_in, r.cut_in_unit), _metres(r.cut_out, r.cut_out_unit))
            for r in ranges
        ]
        optics.bands = [
            (low, high) for low, high in ends if low is not None and high is not None
        ]

    detector = find_detector(instrument, channel)
    if detector is not None:
        settings = channel.detector_settings
        notes = notes_of(ome, detector, f"{ABBERIOR}detector/extension", "extension")
        extra = {key: value for note in notes for key, value in note.items()}
        optics.detector = text(detector.id)
        optics.detector_label = text(detector.model) or optics.detector
        optics.detector_type = extra.get("other_type") or text(detector.type)
        optics.gain = settings.gain if settings.gain is not None else detector.gain
        optics.offset = settings.offset
        optics.voltage = qty(settings.voltage, settings.voltage_unit, "V")
        if extra.get("dead_time_unit") == "s":
            optics.dead_time = float(extra["dead_time"])
    return optics


def _sample(environment: Any | None) -> dict[str, Any]:
    if environment is None:
        return {}
    path = PathBuilder()
    path.add(
        PathSampleInput(id="sample"),
        temperature=qty(environment.temperature, environment.temperature_unit, "degC"),
        humidity=environment.humidity,
        co2=environment.co2_percent,
    )
    return path.set["sample"]


# ---- STEDYCON's own JSON ----


def from_stedycon(scan: Scan, optics: Optics) -> Optics:
    """The same light with what STEDYCON itself recorded of it, which wins over its OME."""
    timing = scan.svi.get("stedPulseTimingParameters") or {}
    beams: list[Beam] = []
    for laser in scan.lasers:
        output = laser.get("laserOutput")
        wavelength, depletes = scan.laser(output)
        pulse = timing.get("depletion" if depletes else "excitation") or {}
        beams.append(
            Beam(
                wavelength=wavelength,
                role=DEPLETION if depletes else EXCITATION,
                intensity=laser.get("power"),
                delay=laser.get("delay"),
                width=pulse.get("width"),
                steps=steps_of(laser),
                name=str(output),
            )
        )
    if beams:
        optics.beams = beams
    optics.serial = serial_number(scan.hardware) or optics.serial
    optics.photons = scan.svi.get("multiPhotonExcitation")
    optics.scanned = True
    optics.steps = steps_of(scan.detector)
    optics.turns = scan.turns
    optics.dwell = scan.frame.get("dwellTime")
    optics.accumulations = scan.frame.get("lineAccumulation")
    optics.bidirectional = scan.frame.get("bidirectionalScan")
    optics.magnification = scan.session.get("magnification") or optics.magnification
    optics.aperture = (
        scan.session.get("numericalAperture")
        or optics.aperture
        or scan.svi.get("numericalAperture")
    )
    # In the sample, where the deconvolution needs it: at the pinhole it is that much larger.
    at_sample = scan.svi.get("pinholeDiameter")
    if at_sample and optics.magnification:
        optics.pinhole = at_sample * optics.magnification
    optics.excites = optics.excites or scan.svi.get("excitationWavelength")
    optics.emits = optics.emits or scan.svi.get("emissionWavelength")
    optics.dye_peak = (scan.detector.get("dye") or {}).get("fluorescencePeak")

    detector = scan.detector_hardware()
    if detector:
        glass = detector.get("filter") or {}
        optics.detector = f"{detector.get('type')} {detector.get('input')}"
        optics.detector_label = optics.detector
        optics.detector_type = detector.get("type")
        optics.bands = [(low, high) for low, high in glass.get("bands") or []]
        optics.tuned = glass.get("type") not in (None, "fixed")
    if scan.detector.get("gateEnable"):
        optics.gate = (scan.detector.get("delay"), scan.detector.get("gateDuration"))
    return optics


def optics_of(
    ome: Any | None,
    image: Any | None,
    channel: Any | None,
    instrument: Any | None,
    scan: Scan | None,
) -> Optics:
    """Everything the file says of one channel's light."""
    optics = from_ome(ome, image, channel, instrument)
    if scan is not None:
        optics = from_stedycon(scan, optics)
    # A laser enabled at no power gave no light.
    optics.beams = [beam for beam in optics.beams if beam.intensity != 0]
    return optics

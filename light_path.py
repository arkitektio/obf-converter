"""What one channel's light went through, from the OME record and STEDYCON's own JSON.

Two readers fill one :class:`Light`; :meth:`Light.path` builds the path from it. Only what a
file states becomes an element: neither program records its dichroics, so there is none.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from mikro.api.schema import (
    ApertureConfigInput,
    ChannelSpectrumInput,
    DetectorConfigInput,
    DetectorGateInput,
    FilterConfigInput,
    FilterNominalInput,
    LightPathEdgeInput,
    LightPathInput,
    LightRole,
    ObjectiveNominalInput,
    OptikitStateInput,
    PartIdentifierInput,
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
    SampleConfigInput,
    ScannerConfigInput,
    SourceConfigInput,
    SourceNominalInput,
    SpectrumInput,
    StageConfigInput,
    StageStateInput,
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
from stedycon import Scan, serial_number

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


def seconds(value: float | None) -> str | None:
    """A time in seconds, spelled in nanoseconds or microseconds."""
    if value is None:
        return None
    if abs(value) < 1e-6:
        return f"{value * 1e9:.6g} ns"
    return f"{value * 1e6:.6g} us"


def _metres(value: Any, unit: Any) -> float | None:
    micrometers = to_micrometer(value, unit)
    return None if micrometers is None else micrometers * 1e-6


@dataclass
class Beam:
    """One light source, and what its light was for."""

    wavelength: float | None = None
    role: LightRole | None = EXCITATION
    intensity: float | None = None
    pulse_width: float | None = None
    pulse_delay: float | None = None
    lamp: str | None = None  # a lamp's type; None: a laser


@dataclass
class Light:
    """What a file says of one channel's light. Lengths in metres, times in seconds."""

    serial: str | None = None
    beams: list[Beam] = field(default_factory=list)
    photons: int | None = None
    scanned: bool = False
    dwell: float | None = None
    accumulations: int | None = None
    bidirectional: bool | None = None
    objective: str | None = None
    magnification: float | None = None
    aperture: float | None = None
    immersion: str | None = None
    working_distance: float | None = None
    medium: str | None = None
    position: StageStateInput | None = None
    sample: SampleConfigInput | None = None
    pinhole: float | None = None
    bands: list[tuple[float, float]] = field(default_factory=list)
    tuned: bool = False  # the band was set, not bought
    detector: str | None = None
    detector_type: str | None = None
    gain: float | None = None
    offset: float | None = None
    voltage: str | None = None
    gate: tuple[float | None, float | None] | None = None
    dead_time: float | None = None
    excites: float | None = None
    emits: float | None = None

    def path(self) -> LightPathInput | None:
        """The path, from the sources over the sample to the detector."""
        elements: list[Any] = []
        edges: list[LightPathEdgeInput] = []
        roles = [
            role for role in LightRole if role in {beam.role for beam in self.beams}
        ]

        def add(element: Any) -> str:
            elements.append(element)
            return element.id

        shared: list[str] = []  # what every beam goes through to the sample, in order
        if self.scanned:
            shared.append(
                add(
                    PathScannerInput(
                        id="scanner",
                        config=ScannerConfigInput(
                            dwell_time=seconds(self.dwell),
                            averaging=self.accumulations,
                            bidirectional=self.bidirectional,
                        ),
                    )
                )
            )
        if self.objective or self.magnification or self.aperture:
            shared.append(
                add(
                    PathObjectiveInput(
                        id="objective",
                        label=self.objective,
                        nominal=ObjectiveNominalInput(
                            magnification=self.magnification,
                            numerical_aperture=self.aperture,
                            immersion=self.immersion,
                            working_distance=metres(self.working_distance),
                        ),
                    )
                )
            )
        stage = add(
            PathStageInput(
                id="stage",
                config=StageConfigInput(position=self.position)
                if self.position
                else None,
                holds=PathSampleInput(id="sample", config=self.sample),
            )
        )

        for beam, name in zip(self.beams, self._names()):
            config = SourceConfigInput(
                intensity=beam.intensity,
                pulse_width=seconds(beam.pulse_width),
                pulse_delay=seconds(beam.pulse_delay),
            )
            nominal = SourceNominalInput(
                wavelength=metres(beam.wavelength, "nm"), lamp_type=beam.lamp
            )
            source = PathLampInput if beam.lamp else PathLaserInput
            add(source(id=name, nominal=nominal, config=config))
            edges.append(
                LightPathEdgeInput(
                    source=name,
                    target=[*shared, stage][0],
                    roles=(beam.role,) if beam.role else None,
                    photons=self.photons
                    if beam.role == EXCITATION and not shared
                    else None,
                )
            )
        for here, there in pairwise([*shared, stage]):
            if self.beams:
                last = there == stage
                edges.append(
                    LightPathEdgeInput(
                        source=here,
                        target=there,
                        roles=tuple(roles) or None,
                        photons=self.photons if last else None,
                        focused=True if last else None,
                        medium=self.medium if last else None,
                    )
                )

        back = [stage]
        if "objective" in shared:
            back.append("objective")
        if self.pinhole is not None:
            # A pinhole that stands still sees a scanned spot only behind the scanner.
            if self.scanned:
                back.append("scanner")
            back.append(
                add(
                    PathPinholeInput(
                        id="pinhole",
                        config=ApertureConfigInput(diameter=metres(self.pinhole)),
                    )
                )
            )
        if self.bands:
            spectra = self._spectra()
            tuned = self.tuned and len(spectra) == 1
            back.append(
                add(
                    PathFilterInput(
                        id="emission-filter",
                        nominal=None if tuned else FilterNominalInput(bands=spectra),
                        config=FilterConfigInput(band=spectra[0]) if tuned else None,
                    )
                )
            )
        if self.detector or self.detector_type:
            gate = self.gate and DetectorGateInput(
                delay=seconds(self.gate[0]), width=seconds(self.gate[1])
            )
            kind = (self.detector_type or "").lower()
            back.append(
                add(
                    PathDetectorInput(
                        id="detector",
                        label=self.detector,
                        behaviour=f"abberior/{kind}" if kind else None,
                        config=DetectorConfigInput(
                            gain=self.gain,
                            offset=self.offset,
                            voltage=self.voltage,
                            gate=gate or None,
                            dead_time=seconds(self.dead_time),
                        ),
                    )
                )
            )
        for here, there in pairwise(back):
            edges.append(
                LightPathEdgeInput(
                    source=here,
                    target=there,
                    roles=(EMISSION,),
                    focused=True if here == stage and there == "objective" else None,
                    medium=self.medium if here == stage else None,
                )
            )

        if len(elements) == 1 and self.position is None and self.sample is None:
            return None
        return LightPathInput(
            identifiers=[PartIdentifierInput(scope=PartScope.UNIT, value=self.serial)]
            if self.serial
            else None,
            elements=elements,
            edges=edges,
        )

    def state(self) -> OptikitStateInput | None:
        """The channel's microscope state: its path, and what a fluorophore is matched by."""
        path = self.path()
        spectrum = None
        if self.excites or self.emits or self.bands:
            spectrum = ChannelSpectrumInput(
                excitation=metres(self.excites, "nm"),
                emission=metres(self.emits, "nm"),
                detection=self._spectra()[0] if len(self.bands) == 1 else None,
            )
        if path is None and spectrum is None:
            return None
        return OptikitStateInput(light_path=path, channel=spectrum)

    def _spectra(self) -> list[SpectrumInput]:
        return [
            SpectrumInput(min=metres(low, "nm"), max=metres(high, "nm"))
            for low, high in self.bands
        ]

    def _names(self) -> list[str]:
        names: list[str] = []
        for beam in self.beams:
            line = f"-{beam.wavelength * 1e9:.4g}" if beam.wavelength else ""
            name = f"{'lamp' if beam.lamp else 'laser'}{line}"
            again = sum(n == name or n.startswith(f"{name}.") for n in names)
            names.append(f"{name}.{again}" if again else name)
        return names


# ---- The OME record ----


def from_ome(
    ome: Any | None, image: Any | None, channel: Any | None, instrument: Any | None
) -> Light:
    """What the OME record says, with Abberior's extensions of it."""
    light = Light()
    if image is not None:
        light.position = _position(image)
        light.sample = _sample(getattr(image, "imaging_environment", None))
        settings = getattr(image, "objective_settings", None)
        light.medium = text(getattr(settings, "medium", None))
    if channel is None:
        return light

    light.excites = _metres(
        channel.excitation_wavelength, channel.excitation_wavelength_unit
    )
    light.emits = _metres(channel.emission_wavelength, channel.emission_wavelength_unit)
    light.pinhole = _metres(channel.pinhole_size, channel.pinhole_size_unit)
    mode = text(channel.acquisition_mode) or ""
    light.scanned = mode.startswith("LaserScanning") or mode == "STED"
    accumulated = notes_of(ome, channel, f"{ABBERIOR}channel/extension", "line")
    if accumulated and "accumulation" in accumulated[0]:
        light.accumulations = int(accumulated[0]["accumulation"])
    if instrument is None:
        return light

    light.serial = serial_number(
        {"serialNumber": getattr(instrument.microscope, "serial_number", None)}
    )
    for source in channel_sources(instrument, channel):
        settings = channel.light_source_settings
        attenuation = getattr(settings, "attenuation", None)
        light.beams.append(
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
            )
        )
    objective = find_objective(instrument, image)
    if objective is not None:
        other = notes_of(ome, objective, f"{ABBERIOR}objective/extension", "extension")
        light.objective = text(objective.model)
        light.magnification = (
            objective.nominal_magnification or objective.calibrated_magnification
        )
        light.aperture = objective.lens_na
        light.immersion = next(
            (note["other_immersion"] for note in other if "other_immersion" in note),
            text(objective.immersion),
        )
        light.working_distance = _metres(
            objective.working_distance, objective.working_distance_unit
        )

    ways = getattr(channel, "light_path", None)
    tuned = notes_of(ome, ways, f"{ABBERIOR}light_path/extension", "TransmittanceRange")
    if tuned:
        light.tuned = True
        light.bands = [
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
        light.bands = [
            (low, high) for low, high in ends if low is not None and high is not None
        ]

    detector = find_detector(instrument, channel)
    if detector is not None:
        settings = channel.detector_settings
        notes = notes_of(ome, detector, f"{ABBERIOR}detector/extension", "extension")
        extra = {key: value for note in notes for key, value in note.items()}
        light.detector = text(detector.model) or text(detector.id)
        light.detector_type = extra.get("other_type") or text(detector.type)
        light.gain = settings.gain if settings.gain is not None else detector.gain
        light.offset = settings.offset
        light.voltage = qty(settings.voltage, settings.voltage_unit, "V")
        if extra.get("dead_time_unit") == "s":
            light.dead_time = float(extra["dead_time"])
    return light


def _position(image: Any) -> StageStateInput | None:
    first = next(iter(image.pixels.planes), None)
    if first is None:
        return None
    where = {
        axis: metres(
            _metres(
                getattr(first, f"position_{axis}"),
                getattr(first, f"position_{axis}_unit"),
            )
        )
        for axis in "xyz"
    }
    return StageStateInput(**where) if any(where.values()) else None


def _sample(environment: Any | None) -> SampleConfigInput | None:
    if environment is None:
        return None
    said = {
        "temperature": qty(
            environment.temperature, environment.temperature_unit, "degC"
        ),
        "humidity": environment.humidity,
        "co2": environment.co2_percent,
    }
    return (
        SampleConfigInput(**said) if any(v is not None for v in said.values()) else None
    )


# ---- STEDYCON's own JSON ----


def from_stedycon(scan: Scan, light: Light) -> Light:
    """The same light with what STEDYCON itself recorded of it, which wins over its OME."""
    timing = scan.svi.get("stedPulseTimingParameters") or {}
    beams: list[Beam] = []
    for laser in scan.lasers:
        wavelength, depletes = scan.laser(laser.get("laserOutput"))
        pulse = timing.get("depletion" if depletes else "excitation") or {}
        beams.append(
            Beam(
                wavelength=wavelength,
                role=DEPLETION if depletes else EXCITATION,
                intensity=laser.get("power"),
                pulse_width=pulse.get("width"),
                pulse_delay=laser.get("delay"),
            )
        )
    if beams:
        light.beams = beams
        light.excites = next(
            (b.wavelength for b in beams if b.role == EXCITATION), light.excites
        )
    light.serial = serial_number(scan.hardware) or light.serial
    light.photons = scan.svi.get("multiPhotonExcitation")
    light.scanned = True
    light.dwell = scan.frame.get("dwellTime")
    light.accumulations = scan.frame.get("lineAccumulation")
    light.bidirectional = scan.frame.get("bidirectionalScan")
    light.magnification = scan.session.get("magnification") or light.magnification
    light.aperture = scan.session.get("numericalAperture") or light.aperture
    # In the sample, where the deconvolution needs it: at the pinhole it is that much larger.
    at_sample = scan.svi.get("pinholeDiameter")
    if at_sample and light.magnification:
        light.pinhole = at_sample * light.magnification
    light.emits = (scan.detector.get("dye") or {}).get(
        "fluorescencePeak"
    ) or light.emits

    detector = scan.detector_hardware()
    if detector:
        glass = detector.get("filter") or {}
        light.detector = f"{detector.get('type')} {detector.get('input')}"
        light.detector_type = detector.get("type")
        light.bands = [(low, high) for low, high in glass.get("bands") or []]
        light.tuned = glass.get("type") not in (None, "fixed")
    if scan.detector.get("gateEnable"):
        light.gate = (scan.detector.get("delay"), scan.detector.get("gateDuration"))
    return light


def channel_state(
    ome: Any | None,
    image: Any | None,
    channel: Any | None,
    instrument: Any | None,
    scan: Scan | None,
) -> OptikitStateInput | None:
    """One channel's microscope state, from everything the file says of it."""
    light = from_ome(ome, image, channel, instrument)
    if scan is not None:
        light = from_stedycon(scan, light)
    return light.state()

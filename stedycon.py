"""What a STEDYCON writes beside the pixels: its own JSON, which says more than its OME.

The file header holds the session (`stedycon_acquisition_begin`: which laser at which power
in which step, with which gate) and the hardware (`stedycon_hardware_configuration`). Each
stack's footer holds an `svi` tag for the deconvolution software: pulse widths, pinhole,
photons. The OME record of the same file names one laser per channel and never the
depletion laser. The keys changed between versions; both spellings are read here.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

PREFIX = "stedycon_"

#: What STEDYCON appends to the name of a stack it stores a second time.
RAW, PHASOR = "raw", "phasor"


def documents(header_metadata: Mapping[str, Any]) -> dict[str, Any]:
    """The file's STEDYCON documents, parsed. Empty: another program wrote it."""
    found: dict[str, Any] = {}
    for key, value in header_metadata.items():
        if key.startswith(PREFIX):
            found[key.removeprefix(PREFIX)] = parsed(value)
    return found


def parsed(value: Any) -> Any:
    """A JSON text as what it says; anything else unchanged."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


@dataclass(frozen=True)
class Scan:
    """How one stack was scanned: its step, its detector and the lasers on with it."""

    step: str
    dye: str
    kind: str | None  # RAW, PHASOR, or None for the image itself
    frame: Mapping[str, Any]
    detector: Mapping[str, Any]
    lasers: list[Mapping[str, Any]]
    session: Mapping[str, Any]
    hardware: Mapping[str, Any]
    svi: Mapping[str, Any] = field(default_factory=dict)

    @property
    def measurement(self) -> str:
        """The dataset this stack is a channel of."""
        return f"{self.step}.{self.kind}" if self.kind else self.step

    @property
    def turns(self) -> str | None:
        """After what its steps took turns: every ``"pixel"``, every ``"line"``, or whatever
        else it says. V4 switched its lasers and detectors by the line and has no word for it."""
        said = self.frame.get("multiplexMode")
        return said or ("line" if "lineEnable" in self.detector else None)

    def laser(self, output: Any) -> tuple[float | None, bool]:
        """A laser output's wavelength in metres, and whether it depletes."""
        lines = [laser.get("wavelength") for laser in self.hardware.get("lasers") or []]
        wavelength = None
        # An index into the hardware's lasers, or since V10 'pulsedExcitation#0', 'sted-775nm'.
        named = re.search(r"#(\d+)$", str(output))
        index = output if isinstance(output, int) else int(named[1]) if named else None
        if index is not None and 0 <= index < len(lines):
            wavelength = lines[index]
        elif stated := re.search(r"(\d+)\s*nm$", str(output)):
            wavelength = int(stated[1]) * 1e-9
        depletion = self.svi.get("depletionWavelength")
        depletes = str(output).startswith("sted") or bool(
            wavelength
            and depletion
            and math.isclose(wavelength, depletion, rel_tol=1e-3)
        )
        return wavelength, depletes

    def detector_hardware(self) -> Mapping[str, Any]:
        """The detector it was read from, as the hardware lists it."""
        given = self.detector.get("input", self.detector.get("detectorInput"))
        digits = re.search(r"\d+$", str(given))
        analog = str(given).startswith("a") or bool(self.detector.get("isPmt"))
        for detector in self.hardware.get("detectors") or []:
            if (
                digits
                and detector.get("input") == int(digits[0])
                and (detector.get("inputType") == "analog") == analog
            ):
                return detector
        return {}


def steps_of(channel: Mapping[str, Any]) -> frozenset[int] | None:
    """The multiplex steps a laser or a detector is on in: a list of steps, or in V4 one flag
    per step. None: it does not say."""
    if "stepEnable" in channel:
        return frozenset(channel["stepEnable"])
    if "lineEnable" in channel:
        return frozenset(i for i, on in enumerate(channel["lineEnable"]) if on)
    return None


def _picked(channels: list[Any], indices: Iterable[int]) -> list[Any]:
    return [channels[i] for i in indices if 0 <= i < len(channels)]


def scan_of(name: str, found: Mapping[str, Any], svi: Any = None) -> Scan | None:
    """The scan behind a stack called `<dye>.<step>[.raw|.phasor]`; None when none is recorded.

    Matched against the names the session lists, never split at the dots: a dye's name may
    hold one.
    """
    session = found.get("acquisition_begin")
    if not isinstance(session, Mapping):
        return None
    bare, _, last = name.rpartition(".")
    kind = last if last in (RAW, PHASOR) else None
    stem = bare if kind else name
    for frame in session.get("frameSteps") or []:
        detectors = _picked(
            session.get("detectorChannels") or [], frame.get("detectorChannels") or []
        )
        for detector in detectors:
            if stem != f"{detector.get('name')}.{frame.get('name')}":
                continue
            on = steps_of(detector)
            lasers = [
                laser
                for laser in _picked(
                    session.get("laserChannels") or [], frame.get("laserChannels") or []
                )
                if on is None or (fires := steps_of(laser)) is None or on & fires
            ]
            hardware = found.get("hardware_configuration")
            svi = parsed(svi)
            return Scan(
                step=str(frame["name"]),
                dye=str(detector["name"]),
                kind=kind,
                frame=frame,
                detector=detector,
                lasers=lasers,
                session=session,
                hardware=hardware if isinstance(hardware, Mapping) else {},
                svi=svi if isinstance(svi, Mapping) else {},
            )
    return None


def serial_number(hardware: Mapping[str, Any]) -> str | None:
    """The microscope's serial; None for the 'STEDYCON-000000' of one that was never given any."""
    serial = str(hardware.get("serialNumber") or "")
    return serial if serial.strip("0") and re.search(r"[1-9]", serial) else None

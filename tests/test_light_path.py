"""What a public STED file (Zenodo 6865168, CC-BY-4.0) says of its light and its scan, held
against the settings its authors wrote down beside it: 640 nm at 3 % with 775 nm at 96.5 %,
561 nm at 7.8 % with 775 nm at 100 %, 64 um pinhole, 15 line accumulations."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from mikro.api.schema import HoldRole, LightRole
from test_obf_recording import find, outline, said

import app as M
from obf_recording import recorded, scanned_axes

HEADER = json.loads((Path(__file__).parent / "stedycon_6865168.json").read_text())


@pytest.fixture(scope="module")
def datasets():
    """Each dataset of the file as it is recorded, by the step of the scan it was."""
    ome = M.try_parse_ome(
        SimpleNamespace(header=SimpleNamespace(metadata=HEADER["header"]))
    )
    stacks = [
        SimpleNamespace(
            name=name,
            dims=("Y", "X"),
            shape=(1145, 1315),
            footer=SimpleNamespace(tag_dictionary={"svi": svi}),
        )
        for name, svi in HEADER["svi"].items()
    ]
    groups = M.group_stacks(stacks, ome, M.stedycon_documents(HEADER["header"]))
    assert {g.key: [m.scan.dye for m in g.members] for g in groups} == {
        "Confocal": ["STAR RED", "STAR ORANGE"],
        "STED": ["STAR RED", "STAR ORANGE"],
    }
    return {
        g.key: recorded(
            M.sources_of([(member, 0) for member in g.members], False),
            scanned_axes(("Y", "X"), ("c", "y", "x")),
            {"c": 2, "y": 1145, "x": 1315},
        )
        for g in groups
    }


def test_only_the_sted_step_has_a_depletion_beam(datasets):
    parts = {
        key: {e.id: e for e in how.recorded_with.light_path.elements}
        for key, how in datasets.items()
    }
    assert {i for i in parts["Confocal"] if i.startswith("laser")} == {"laser-640", "laser-561"}
    assert {i for i in parts["STED"] if i.startswith("laser")} == {
        "laser-640",
        "laser-561",
        "laser-775",
    }
    path = datasets["STED"].recorded_with.light_path
    roles = {edge.source: edge.roles for edge in path.edges}
    assert roles["laser-640"] == (LightRole.EXCITATION,)
    assert roles["laser-775"] == (LightRole.DEPLETION,)
    assert [i.value for i in path.identifiers] == ["SY-192101"]
    assert parts["STED"]["objective"].nominal.numerical_aperture == 1.46
    [band] = parts["STED"]["apd-0-band"].nominal.bands
    assert (said(band.min), said(band.max)) == ("650 nm", "700 nm")


def test_a_sted_scan_takes_turns_by_the_line(datasets):
    assert outline(datasets["STED"].recording) == [
        "HOLD stage pinhole",
        "  LOOP y IN_TURN",
        "    HOLD laser-640 laser-775",
        "      LOOP line accumulation x15 SUM",
        "        LOOP x",
        "          LOOP pulse xNone TOGETHER SUM",
        "            HOLD laser-640",
        "            HOLD laser-775",
        "            READ apd-0 -> [0]",
        "    HOLD laser-561 laser-775",
        "      LOOP line accumulation x15 SUM",
        "        LOOP x",
        "          LOOP pulse xNone TOGETHER SUM",
        "            HOLD laser-561",
        "            HOLD laser-775",
        "            READ apd-1 -> [1]",
    ]
    tree = datasets["STED"].recording
    lit = [
        {s.part: s.intensity.number for s in hold.settings}
        for hold in tree.do[0].do
    ]
    assert lit == [
        {"laser-640": 0.03, "laser-775": 0.965471946},
        {"laser-561": 0.078, "laser-775": 1.0},
    ]
    stage, pinhole = tree.settings
    assert said(stage.x) == "-6720.90007 μm"
    assert said(pinhole.diameter) == "64 μm"


def test_what_happened_within_every_pulse(datasets):
    pulse = next(b for b in find(datasets["STED"].recording, "LOOP") if b.name == "pulse")
    excites, depletes, _ = pulse.do
    assert [(said(b.at), said(b.duration)) for b in pulse.do] == [
        ("-200 ps", "100 ps"),
        ("0 s", "1 ns"),
        ("1 ns", "6 ns"),
    ]
    assert (excites.role, depletes.role) == (None, HoldRole.DEPLETION)
    pixel = next(b for b in find(datasets["STED"].recording, "LOOP") if b.over and b.over[0].axis == "x")
    assert said(pixel.every) == "10 μs"


def test_its_confocal_overview_takes_turns_by_the_pixel_and_has_no_gate(datasets):
    assert outline(datasets["Confocal"].recording) == [
        "HOLD stage pinhole",
        "  LOOP y",
        "    LOOP x IN_TURN",
        "      HOLD laser-640 TOGETHER",
        "        READ apd-0 -> [0]",
        "        LOOP pulse xNone",
        "          HOLD laser-640",
        "      HOLD laser-561 TOGETHER",
        "        READ apd-1 -> [1]",
        "        LOOP pulse xNone",
        "          HOLD laser-561",
    ]
    for read in find(datasets["Confocal"].recording, "READ"):
        assert (read.at, said(read.duration)) == (None, "5 μs")


def test_each_dataset_began_when_its_own_step_did(datasets):
    confocal, sted = datasets["Confocal"].started_at, datasets["STED"].started_at
    assert confocal.isoformat() == "2021-10-28T12:43:20.001000+02:00"
    assert (sted - confocal).total_seconds() == pytest.approx(16.693)


def test_a_channel_has_its_wavelength_and_the_dye_is_not_the_microscopes(datasets):
    claims = {c.name: c.value.numbers for c in datasets["STED"].stated}
    assert claims["Emission wavelength"] == (675, 600)
    assert list(claims) == ["Emission wavelength", "Exposure time"]
    assert "Excitation wavelength" not in claims  # its lasers show it

"""What a public STED file (Zenodo 6865168, CC-BY-4.0) says of its light, held against the
settings its authors wrote down beside it: 640 nm at 3 % with 775 nm at 96.5 %, 561 nm at
7.8 % with 775 nm at 100 %, 64 um pinhole, 15 line accumulations."""

import json
from pathlib import Path
from types import SimpleNamespace

from mikro.api.schema import LightRole

import app as M

HEADER = json.loads((Path(__file__).parent / "stedycon_6865168.json").read_text())


def stacks():
    return [
        SimpleNamespace(
            name=name,
            dims=("Y", "X"),
            shape=(1145, 1315),
            footer=SimpleNamespace(tag_dictionary={"svi": svi}),
        )
        for name, svi in HEADER["svi"].items()
    ]


def said(quantity):
    return quantity.to_pint_string()


def test_a_sted_image_and_its_confocal_overview():
    """Two dyes scanned in one step are one dataset, and only the STED step has a depletion beam."""
    ome = M.try_parse_ome(
        SimpleNamespace(header=SimpleNamespace(metadata=HEADER["header"]))
    )
    documents = M.stedycon_documents(HEADER["header"])
    groups = {g.key: g.members for g in M.group_stacks(stacks(), ome, documents)}
    assert {key: [m.scan.dye for m in members] for key, members in groups.items()} == {
        "Confocal": ["STAR RED", "STAR ORANGE"],
        "STED": ["STAR RED", "STAR ORANGE"],
    }

    def lit(member):
        [channel] = member.image.pixels.channels
        state = M.channel_state(
            member.ome, member.image, channel, member.instrument, member.scan
        )
        return state.light_path

    beams = {}
    for key, members in groups.items():
        for member in members:
            path = lit(member)
            role = {edge.source: edge.roles for edge in path.edges}
            beams[key, member.scan.dye] = {
                (said(e.nominal.wavelength), e.config.intensity, role[e.id])
                for e in path.elements
                if e.kind == "LASER"
            }
    excites, depletes = (LightRole.EXCITATION,), (LightRole.DEPLETION,)
    assert beams == {
        ("Confocal", "STAR RED"): {("640 nm", 0.016, excites)},
        ("Confocal", "STAR ORANGE"): {("561 nm", 0.059, excites)},
        ("STED", "STAR RED"): {
            ("640 nm", 0.03, excites),
            ("775 nm", 0.965471946, depletes),
        },
        ("STED", "STAR ORANGE"): {("561 nm", 0.078, excites), ("775 nm", 1, depletes)},
    }

    path = lit(groups["STED"][0])
    parts = {element.id: element for element in path.elements}
    assert [i.value for i in path.identifiers] == ["SY-192101"]
    assert said(parts["pinhole"].config.diameter) == "64 μm"
    assert parts["scanner"].config.averaging == 15
    assert said(parts["scanner"].config.dwell_time) == "10 μs"
    assert parts["objective"].nominal.numerical_aperture == 1.46
    [band] = parts["emission-filter"].nominal.bands
    assert (said(band.min), said(band.max)) == ("650 nm", "700 nm")
    gate = parts["detector"].config.gate
    assert (said(gate.delay), said(gate.width)) == ("1 ns", "6 ns")
    assert said(parts["stage"].config.position.x) == "-6720.90007 μm"
    assert lit(groups["Confocal"][0]).elements[-1].config.gate is None

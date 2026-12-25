"""How a recording is put together where only an OME record says anything: when each plane was
taken tells which dye came first, and nothing is told that the record does not."""

import datetime
from types import SimpleNamespace

import pytest

from light_path import Beam, Optics
from obf_recording import Source, recorded, scanned_axes

DAY = datetime.datetime(2024, 5, 1, 9, 0, tzinfo=datetime.UTC)


def said(value):
    """A quantity, or the value of a setting or a time."""
    if value is None:
        return None
    if getattr(value, "kind", None) == "LIST":
        return [round(number, 3) for number in value.numbers]
    if getattr(value, "kind", None) == "LINEAR":
        return f"{value.axis}: {said(value.start)} + {said(value.step)}"
    if getattr(value, "kind", None) == "CONSTANT":
        return said(value.quantity) if value.quantity is not None else value.number
    return value.to_pint_string()


def outline(block, depth=0):
    """A recording, a line per block."""
    if block.kind == "LOOP":
        what = (
            ",".join(cut.axis for cut in block.over)
            if block.over
            else f"{block.name} x{block.times}"
        )
    elif block.kind == "HOLD":
        what = " ".join(setting.part for setting in block.settings)
    elif block.kind == "READ":
        what = f"{block.part} -> {[cut.start for cut in block.into or ()]}"
    else:
        what = ""
    order = f" {block.how.value}" if getattr(block, "how", None) else ""
    order += f" {block.combined.value}" if getattr(block, "combined", None) else ""
    lines = [f"{'  ' * depth}{block.kind}{what and f' {what}'}{order}"]
    for inner in getattr(block, "do", None) or ():
        lines += outline(inner, depth + 1)
    return lines


def find(block, kind):
    if block.kind == kind:
        yield block
    for inner in getattr(block, "do", None) or ():
        yield from find(inner, kind)


def image(planes, date=DAY):
    """An OME image of one channel; a plane: (t, z, seconds, (x, y, z))."""
    return SimpleNamespace(
        acquisition_date=date,
        annotation_refs=[],
        pixels=SimpleNamespace(
            planes=[
                SimpleNamespace(
                    the_c=0,
                    the_t=t,
                    the_z=z,
                    delta_t=delta,
                    delta_t_unit="s",
                    exposure_time=0.5,
                    exposure_time_unit="s",
                    **{f"position_{a}": at for a, at in zip("xyz", where, strict=True)},
                    **{f"position_{a}_unit": "µm" for a in "xyz"},
                )
                for t, z, delta, where in planes
            ]
        ),
    )


def dye(n, image, *, scanned=True, **more):
    """A channel of its own detector and laser."""
    optics = Optics(
        beams=[Beam(wavelength=(488 + 73 * n) * 1e-9, intensity=0.1)],
        scanned=scanned,
        detector=f"APD {n}",
        **more,
    )
    return Source(range(n, n + 1), optics, None, image)


def stack(starts, at=(1.0, 2.0)):
    return image([(0, z, start, (*at, 0.5 * z)) for z, start in enumerate(starts)])


STACK = scanned_axes(("Z", "Y", "X"), ("c", "z", "y", "x"))
SIZES = {"c": 2, "z": 3, "y": 8, "x": 8}


def of(*sources, axes=STACK, sizes=SIZES, **more):
    return recorded(sources, axes, {**sizes, "c": len(sources)}, **more)


def test_a_dye_scanned_after_the_whole_stack_of_the_other():
    how = of(dye(0, stack([0, 1, 2])), dye(1, stack([10, 11, 12])))
    assert outline(how.recording) == [
        "HOLD stage IN_TURN",
        "  HOLD laser-488",
        "    LOOP z",
        "      LOOP y",
        "        LOOP x",
        "          READ apd-0 -> [0]",
        "  HOLD laser-561",
        "    LOOP z",
        "      LOOP y",
        "        LOOP x",
        "          READ apd-1 -> [1]",
    ]
    first, second = how.recording.do
    assert (said(first.at), said(second.at)) == ("0 s", "10 s")
    assert said(second.do[0].starts) == [0, 1, 2]
    assert said(how.recording.settings[0].z) == "z: 0 µm + 0.5 µm"
    assert how.started_at == DAY


def test_a_dye_scanned_after_the_other_in_every_plane():
    how = of(dye(0, stack([0, 2, 4])), dye(1, stack([1, 3, 5])))
    [planes] = how.recording.do
    assert outline(planes)[:2] == ["LOOP z IN_TURN", "  HOLD laser-488"]
    assert said(planes.starts) == [0, 2, 4]
    assert [said(step.at) for step in planes.do] == ["0 s", "1 s"]


def test_dyes_of_the_same_time_are_in_an_order_nobody_said():
    how = of(dye(0, stack([0, 1, 2])), dye(1, stack([0, 1, 2])))
    [planes] = how.recording.do
    assert outline(planes)[0] == "LOOP z UNKNOWN"
    assert said(planes.starts) == [0, 1, 2]


def test_only_the_start_of_each_stack_is_known():
    """Whether the second waited for the whole of the first is not."""
    late = stack([None] * 3)
    late.acquisition_date = DAY + datetime.timedelta(seconds=7)
    how = of(dye(0, stack([None] * 3)), dye(1, late))
    assert outline(how.recording)[0] == "HOLD stage UNKNOWN"
    assert [said(step.at) for step in how.recording.do] == ["0 s", "7 s"]
    assert not any(loop.starts for loop in find(how.recording, "LOOP"))


def test_planes_that_share_a_time_are_not_told_apart():
    planes = [(t, z, 10.0 * t, (1.0, 2.0, 0.5 * z)) for t in range(2) for z in range(3)]
    axes = scanned_axes(("T", "Z", "Y", "X"), ("t", "c", "z", "y", "x"))
    how = of(dye(0, image(planes)), axes=axes, sizes={**SIZES, "t": 2})
    [times] = how.recording.do
    assert (outline(times)[:2], said(times.starts)) == (["LOOP t", "  LOOP z"], [0, 10])
    assert times.do[0].starts is None


def test_a_mosaic_says_where_the_stage_was_for_every_tile():
    planes = [(n, 0, 2.0 * n, (100.0 * (n % 2), 50.0 * n * n, 3.0)) for n in range(4)]
    axes = scanned_axes(("T", "Z", "Y", "X"), ("tile", "c", "y", "x"))
    sizes = {"tile": 4, "y": 8, "x": 8}
    how = of(dye(0, image(planes)), axes=axes, sizes=sizes)
    stage = next(s for s in how.recording.settings if s.part == "stage")
    assert (said(stage.x), said(stage.y)) == ([0, 100, 0, 100], [0, 50, 200, 450])
    assert said(stage.z) == "3 µm"
    assert said(how.recording.do[0].starts) == [0, 2, 4, 6]

    axes = scanned_axes(("T", "Z", "Y", "X"), ("c", "y", "x"))
    alone = of(dye(0, image(planes)), axes=axes, sizes={"y": 8, "x": 8}, tile=3)
    stage = next(s for s in alone.recording.settings if s.part == "stage")
    assert (said(stage.x), said(stage.y)) == ("100 µm", "450 µm")
    assert alone.started_at == DAY + datetime.timedelta(seconds=6)


def test_an_arrival_time_is_made_by_the_detector_and_not_scanned():
    axes = scanned_axes(("T", "Y", "X"), ("t", "c", "y", "x"), "t", 50e-12)
    source = dye(0, stack([0]), dwell=1e-5)
    how = of(source, axes=axes, sizes={"t": 250, "y": 8, "x": 8})
    assert outline(how.recording)[1:] == [
        "  LOOP y",
        "    LOOP x",
        "      LOOP pulse xNone SUM",
        "        READ apd-0 -> [0]",
    ]
    [read] = find(how.recording, "READ")
    assert read.gives == ("t",)
    assert said(read.settings[0].time_resolution) == "50 ps"
    assert read.settings[0].mode.text == "COUNTING"


def test_a_picture_taken_at_once_is_one_read_as_long_as_its_exposure():
    axes = scanned_axes(("Y", "X"), ("c", "y", "x"))
    how = of(dye(0, stack([0]), scanned=False), axes=axes, sizes={"y": 8, "x": 8})
    [read] = find(how.recording, "READ")
    assert (read.gives, said(read.duration)) == (("y", "x"), "500 ms")
    assert how.stated is None


def test_the_samples_of_a_packed_pixel_are_one_read():
    axes = scanned_axes(("Y", "X", "S"), ("c", "y", "x"))
    source = Source(range(3), Optics(), None, stack([0]))
    how = recorded([source], axes, {"c": 3, "y": 8, "x": 8}, packed=True)
    [read] = find(how.recording, "READ")
    assert (read.part, read.gives, read.into) == (None, ("c", "y", "x"), None)


def test_a_detector_on_in_several_steps_is_read_in_each_with_its_lasers():
    def lit(*steps):
        return frozenset(steps)

    both = Optics(
        beams=[Beam(488e-9, intensity=0.1, steps=lit(0)), Beam(561e-9, intensity=0.2, steps=lit(1))],
        scanned=True,
        steps=lit(0, 1),
        turns="line",
        detector="APD 0",
    )
    one = Optics(
        beams=[Beam(561e-9, intensity=0.2, steps=lit(1))],
        scanned=True,
        steps=lit(1),
        turns="line",
        detector="APD 1",
    )
    axes = scanned_axes(("Y", "X"), ("c", "y", "x"))
    how = of(Source(range(1), both), Source(range(1, 2), one), axes=axes, sizes={"y": 8, "x": 8})
    assert outline(how.recording) == [
        "LOOP y IN_TURN",
        "  HOLD laser-488",
        "    LOOP x",
        "      READ apd-0 -> [0]",
        "  HOLD laser-561",
        "    LOOP x TOGETHER",
        "      READ apd-0 -> [0]",
        "      READ apd-1 -> [1]",
    ]


def note(owner, text):
    """Imspector's own end of an image, as an XML annotation of it."""
    end = SimpleNamespace(
        qname="{x}acquisition_end_date", attributes={}, text=text, children=[]
    )
    owner.annotation_refs = [SimpleNamespace(id="A")]
    return SimpleNamespace(
        structured_annotations=[
            SimpleNamespace(
                id="A",
                namespace="abberior-instruments.com/ome/image/extension",
                value=SimpleNamespace(any_elements=[end]),
            )
        ]
    )


@pytest.mark.parametrize(
    "text, ended",
    [
        ("2024-05-01T09:05:00+00:00", DAY + datetime.timedelta(minutes=5)),
        ("2024-05-01T09:05:00", None),  # in which zone?
        ("2024-05-01T08:00:00+00:00", None),  # before it began
    ],
)
def test_it_ends_when_the_file_says(text, ended):
    planes = stack([0, 1, 2])
    source = dye(0, planes)
    source = Source(source.channels, source.optics, note(planes, text), planes)
    assert of(source).ended_at == ended


@pytest.mark.parametrize("date", [None, DAY.replace(tzinfo=None)])
def test_a_time_in_no_zone_is_not_said(date):
    planes = stack([0, 1, 2])
    planes.acquisition_date = date
    how = of(dye(0, planes))
    assert how.started_at is None
    assert said(next(find(how.recording, "LOOP")).starts) == [0, 1, 2]


def test_a_stack_nothing_is_known_of_has_no_recording():
    axes = scanned_axes(("Y", "X"), ("c", "y", "x"))
    how = recorded([Source(range(1), Optics())], axes, {"c": 1, "y": 8, "x": 8})
    assert (how.recorded_with, how.recording, how.stated) == (None, None, None)

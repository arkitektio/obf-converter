"""Offline checks: the declaration, and grouping stacks into acquisitions (a wrong group
would upload a projection as a channel, or split one image into four)."""

import app as M


def test_the_app_declares_its_action():
    """One action, taking a mikro file; the client and the task are injected."""
    declaration = M.app.registry.to_implement_agent_input().model_dump(
        mode="json", exclude_none=True
    )
    [implementation] = declaration["implementations"]
    assert implementation["interface"] == "convert_obf_file_to_datasets"
    args = {arg["key"]: arg for arg in implementation["definition"]["args"]}
    assert args["file"]["identifier"] == "@mikro/file"
    assert "mikro" not in args and "task" not in args


def test_stack_names_split_into_measurement_and_dye():
    name = "Overview 8/Image 3/17:28:01/STAR RED"
    assert M.measurement_key(name) == "Overview 8/Image 3/17:28:01"
    assert M.channel_component(name) == "STAR RED"
    # Imspector's own projections are dropped; a bracket alone is not a reducer call.
    assert M.is_derived("Overview 8/Image 3/17:28:01/max(Z,STAR RED)")
    assert not M.is_derived(name)
    assert not M.is_derived("Alexa 405 (maximum)")
    assert not M.is_derived("max things/GFP")


def test_stacks_without_an_exposure_are_processed():
    from types import SimpleNamespace

    def member(index, exposures):
        image = None
        if exposures is not None:
            planes = [SimpleNamespace(exposure_time=e) for e in exposures]
            image = SimpleNamespace(pixels=SimpleNamespace(planes=planes))
        return M.Member(index, SimpleNamespace(name=f"m/{index}"), image, None)

    scanned = member(0, [0.6, 0.6])
    deconvolved = member(1, [None, None])
    unrecorded = member(2, None)

    assert [m.index for m in M.unexposed([scanned, deconvolved, unrecorded])] == [1, 2]

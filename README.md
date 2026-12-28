# obf-converter

Converts Imspector (Abberior) OBF/MSR files into mikro datasets, one pyramided
multi-channel `ArrayDataset` per acquisition.

## The action

**Convert OBF file to Datasets** (`convert_obf_file_to_datasets`) takes a mikro `File`
(`.obf` or `.msr`), plus `levels`, `method` (the pyramid reducer), `stage_scene`,
`world_name` and `split_mosaic`.

- Imspector writes one single-channel stack per dye and its own projections
  (`max(Z,STAR RED)`) beside them. Stacks are grouped by measurement and merged along the
  channel axis; the projections are skipped, and so is every stack the embedded OME
  record gives no exposure time (`MLE(...)`, `Gauss(...)`: computed, not scanned).
- A STEDYCON file scans its dyes in steps (`Confocal`, `STED`), and one step is one
  dataset. Its `.raw` stacks are skipped: they hold the photons before the detector's dead
  time was corrected. A `.phasor` stack becomes a dataset of its own, with the phasor
  coordinates `g` and `s` of each dye as channels, and is left out of the scene.
- Every dataset says what it was recorded with and how ([below](#recordings)). For a
  STEDYCON file that is read from Abberior's own JSON, the only place that names the
  depletion laser; otherwise from the OME record. The raw headers are kept with
  the file (`setFileMetadata`): one per stack, and Abberior's JSON once for the whole file.
- Pixel sizes come from the stack header where the footer declares the axis in metres;
  stage positions from the embedded OME record, when there is one. Calibrated
  acquisitions are placed in one micrometer space and staged in one scene, one layer per
  channel.
- An overview recorded along the time axis (one stage position per index) is a mosaic:
  one dataset with a `tile` axis, placed where tile 0 was. `split_mosaic` uploads one
  dataset per tile instead, each at its own stage position.
- A seconds-unit axis spanning less than a microsecond is typed as FLIM microtime.

## Recordings

- **`recordedWith`** is the light path of all channels as one (`light_path.py`): the lasers,
  the scanner, the objective, the sample on the stage, and back through the pinhole and the
  emission filters to the detectors. Every hop says what the light is there for.
- **`recording`** is what was done, as blocks in blocks (`obf_recording.py`): loops over the
  planes, lines and pixels, what was held meanwhile, and which detector read which channel.
- **`startedAt`** is the image's date and the `DeltaT` of its first plane; the other planes'
  are the `starts` of their loops. **`endedAt`** is there where Imspector wrote it down. A
  time without a zone is not said.

A STEDYCON's `multiplexMode`, and which of its lasers and detectors are on in which step, are
the order of the blocks. Every other file has only the times of its planes:

| Dyes took turns | Blocks, from the outside in |
|---|---|
| by the pixel | planes, lines, accumulations, pixels, steps in turn, detectors |
| by the line | planes, lines, steps in turn, accumulations, pixels, detectors |
| one after the other, by their times | the slow axes around them, dyes in turn, the axes each went through |
| all at the same time | planes, dyes in an UNKNOWN order, lines, pixels |

- **Only what the file states is there.** Neither program names its dichroics. In a scan by
  the line, whether the accumulated lines of one dye followed each other is not stated either:
  the blocks have them so.
- **Pulses** are a loop in the pixel, without its rate, which the file does not have. When a
  laser fired in it, when the depletion laser did, and when the gate of a detector was open
  are counted from the trigger, as STEDYCON counts them. A detector with a gate, or one that
  times every photon (FLIM), reads once per pulse; any other for the whole dwell time.
- **Accumulated lines and pulses** are added up (`SUM`), except in a phasor, which is calculated.
  A detector that timed every photon counted them, so its values are in `photon`; of any other
  the file does not say.
- **Mosaics.** The stage has a position per `tile`. Split, every tile has its own time too.
- **Claims** are what no part would show: the emission wavelength, an
  excitation without a laser of that line, and how long a scanned plane was exposed.

## The reader

`obffile.py` is a bundled fork of Christoph Gohlke's
[obffile](https://github.com/cgohlke/obffile) (BSD-3-Clause). It memory-maps an
uncompressed stack, reads one outer index of a compressed stack from its flush points,
and streams a whole compressed stack into a scratch Zarr instead of into RAM. Set
`MIKRO_SCRATCH_DIR` for large files where `/tmp` is a tmpfs.

## Developing

```sh
uv run pytest             # offline: no server
uv run arkitekt check
uv run arkitekt plugin build -p linux/amd64
```

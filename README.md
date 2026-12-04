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
- Pixel sizes come from the stack header where the footer declares the axis in metres;
  stage positions from the embedded OME record, when there is one. Calibrated
  acquisitions are placed in one micrometer space and staged in one scene, one layer per
  channel.
- An overview recorded along the time axis (one stage position per index) is a mosaic:
  one dataset with a `tile` axis, placed where tile 0 was. `split_mosaic` uploads one
  dataset per tile instead, each at its own stage position.
- A seconds-unit axis spanning less than a microsecond is typed as FLIM microtime.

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

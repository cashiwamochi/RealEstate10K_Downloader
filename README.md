# RealEstate10K Downloader
Download the video frames specified by the [RealEstate10K dataset](https://google.github.io/realestate10k/download.html).

## Setup

Use Python 3.12, [FFmpeg](https://ffmpeg.org/download.html), and [Node.js](https://nodejs.org/) 22+ or [Deno](https://deno.com/) 2.3+ on PATH.

```sh
python -m pip install -r requirements.txt
```

Download and extract the [official metadata archive](https://storage.googleapis.com/realestate10k-public-files/RealEstate10K.tar.gz) into `RealEstate10K/train/` and `RealEstate10K/test/`. Only use videos you are authorized to download and process.

## How to use

Start with the README example (59 PNGs).

```sh
python generate_dataset.py test --sequence 0c4c5d5f751aabf5
```

Use `python generate_dataset.py test` or `python generate_dataset.py train` for an entire split. The full dataset requests over 10 million frames. Check storage and network capacity first.

Use `--limit N` for the first N sequences or `--video PATH` with `--sequence` to extract from an existing video on the same timeline. Use `--data-root`, `--output-root`, and `--ffmpeg` to override default paths.

A repeated command skips valid output and repairs missing, corrupt, or incorrectly sized images. Keep `dataset/.realestate10k/` with the PNGs. Use a separate output root if the source or dimensions change.

Output is stored in `dataset/<split>/<sequence>/<timestamp_us>.png`. As before, images at least 1000px wide are resized to half their dimensions. Failures are listed in `failed_videos_<split>.txt` and `failed_videos_<split>.jsonl` with error details. Failed runs exit nonzero.

## Optional camera visualization

```sh
python -m pip install open3d numpy
python vizualizer.py RealEstate10K/test/0c4c5d5f751aabf5.txt
```

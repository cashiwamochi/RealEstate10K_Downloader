# RealEstate10K Downloader

Build PNG sequences from the [RealEstate10K camera trajectories](https://google.github.io/realestate10k/download.html). Each text file identifies a YouTube video and the frame timestamps to extract. Several sequences can share one video.

## Setup

Use Python 3.12 and [FFmpeg](https://ffmpeg.org/download.html). For YouTube downloads, install [Node.js](https://nodejs.org/) 22+ or [Deno](https://deno.com/) 2.3+ on PATH. The script enables installed Node and Deno runtimes for yt-dlp. See the [yt-dlp JavaScript guide](https://github.com/yt-dlp/yt-dlp/wiki/EJS) for runtime requirements.

Run these commands from the repository root in your Python environment.

```sh
python -m pip install -r requirements.txt
ffmpeg -version
python generate_dataset.py --help
```

If FFmpeg is outside PATH, pass `--ffmpeg "/path/to/ffmpeg"`. You can also install `imageio-ffmpeg` with pip and get its executable path with `python -c "import imageio_ffmpeg as f; print(f.get_ffmpeg_exe())"`.

Download the [official metadata archive](https://storage.googleapis.com/realestate10k-public-files/RealEstate10K.tar.gz) and extract it once. The archive contains camera poses and timestamps. Videos are fetched when you run the downloader. Only use videos you are authorized to download and process.

```text
RealEstate10K/
  test/
    0c4c5d5f751aabf5.txt
    ...
  train/
    ...
```

If you see a missing or empty split error, check that the archive finished extracting and the folder isn't nested twice. Use `--data-root PATH` to point to the directory containing both splits.

## Start with one sequence

```sh
python generate_dataset.py test --sequence 0c4c5d5f751aabf5
```

With the original test metadata, expect **59 PNGs** in `dataset/test/0c4c5d5f751aabf5/`. A successful first run ends with `Summary: succeeded=1 skipped=0 failed=0`. Run the same command again to verify the output. A complete sequence is skipped before any network access.

| Task | Command |
|---|---|
| First three test sequences in filename order | `python generate_dataset.py test --limit 3` |
| One sequence from a local video, offline | `python generate_dataset.py test --sequence 0c4c5d5f751aabf5 --video "my video.mp4" --output-root local-frames` |
| Full test split | `python generate_dataset.py test` |
| Full training split | `python generate_dataset.py train` |

**Check available storage and network capacity before running a full split.** The two splits together request over 10 million frames. `--limit` counts sequences, and `--sequence` takes a single file stem. Local mode requires the same metadata and a video aligned with the original timeline. The input video is left untouched.

## Output and recovery

- Files use `<output-root>/<split>/<sequence>/<timestamp_us>.png`. Filenames preserve the original microseconds. FFmpeg seeks to the timestamp rounded down to milliseconds for compatibility. Pillow halves each dimension with bilinear interpolation for widths of 1,000 pixels or more.
- yt-dlp selects a video-only stream, preferring direct HTTPS. It prints the selected format and dimensions. Each source is downloaded once per run for all pending sequences that share it. Temporary videos are removed after processing. Video availability and resolution can change.
- To resume, **repeat the same command**. The script checks PNG names, integrity, decoding and dimensions. It writes replacements through temporary files and preserves valid frames. Repairs may download the source again. Keep `<output-root>/.realestate10k/` with the images. For old outputs without this state, the first run reads the source to establish the expected dimensions.
- A changed source, changed frame dimensions or unexpected PNGs are reported without deleting the existing files. Check the input or use a separate `--output-root`. Do not run two jobs against the same sequence and output root at once.

The summary counts sequences. Failures for individual sequences allow other sequences to continue. A failed run exits nonzero. The following files in the working directory are append-only histories, so old entries remain after a successful retry.

| File | Contents |
|---|---|
| `failed_videos_<split>.txt` | One failed sequence ID per line |
| `failed_videos_<split>.jsonl` | Sequence ID, video ID, stage, timestamp in microseconds when applicable, and reason |

For a download failure, check the video availability, the JS runtime and `python -m pip install -U "yt-dlp[default]"`. Private or removed videos may remain unavailable. For extraction failures, check that the local video covers the requested time and FFmpeg can decode it.

## Optional camera viewer

Install the viewer dependencies separately. Open3D requires a graphical desktop.

```sh
python -m pip install -r requirements-visualizer.txt
python vizualizer.py RealEstate10K/test/0c4c5d5f751aabf5.txt
```

## Tests

```sh
python -m unittest discover -s tests -v
```

Tests use generated videos, temporary directories and a simulated downloader. Put FFmpeg on PATH. Viewer tests run when their optional dependencies are installed. The single-sequence example above is a separate live check.

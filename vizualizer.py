"""Show a RealEstate10K camera trajectory relative to its first frame."""

import argparse
import sys

try:
    import numpy as np
    import open3d as o3d
except (ImportError, OSError) as exc:
    IMPORT_ERROR = exc
else:
    IMPORT_ERROR = None


def read_poses(filepath):
    poses = []
    with open(filepath, encoding="utf-8-sig") as stream:
        if not stream.readline().strip().startswith(("http://", "https://")):
            raise ValueError("line 1: expected a video URL")
        for line_number, line in enumerate(stream, start=2):
            fields = line.split()
            if not fields:
                continue
            if len(fields) != 19 or not fields[0].isdecimal():
                raise ValueError(f"line {line_number}: expected a timestamp and 18 numbers")
            try:
                values = np.asarray(fields[1:], dtype=float)
            except ValueError as exc:
                raise ValueError(f"line {line_number}: invalid number") from exc
            if not np.isfinite(values).all():
                raise ValueError(f"line {line_number}: expected finite numbers")

            # The last 12 columns map world coordinates into this camera.
            world_to_camera = np.eye(4)
            world_to_camera[:3] = values[-12:].reshape(3, 4)
            if not poses:
                world_to_first = world_to_camera
            try:
                poses.append(world_to_first @ np.linalg.inv(world_to_camera))
            except np.linalg.LinAlgError as exc:
                raise ValueError(f"line {line_number}: singular camera pose") from exc
    if not poses:
        raise ValueError("no camera poses found")
    return poses


def main(filepath):
    if IMPORT_ERROR is not None:
        print(
            f"Could not load NumPy or Open3D: {IMPORT_ERROR}\n"
            "Install the viewer dependencies with "
            "python -m pip install -r requirements-visualizer.txt",
            file=sys.stderr,
        )
        return 1
    try:
        poses = read_poses(filepath)
    except (OSError, ValueError) as exc:
        print(f"{filepath}: {exc}", file=sys.stderr)
        return 1

    create_frame = o3d.geometry.TriangleMesh.create_coordinate_frame
    coordinates = [create_frame(size=0.15)]
    for pose in poses:
        frame = create_frame(size=0.1)
        frame.transform(pose)
        coordinates.append(frame)
    o3d.visualization.draw_geometries(coordinates)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("filepath", help="RealEstate10K pose file (.txt)")
    sys.exit(main(parser.parse_args().filepath))

"""Inspect one OV/DVS evidence archive without changing it."""

import argparse
import gzip
import json
from pathlib import Path
import zlib

import numpy as np

GRID_SHAPE = (2, 120, 160)
GRID_BYTES = int(np.prod(GRID_SHAPE)) * 4


def packets(data, payload_key, offsets_key):
    payload = data[payload_key]
    offsets = data[offsets_key]
    if (payload.ndim != 1 or payload.dtype != np.uint8 or offsets.ndim != 1
            or offsets.dtype != np.uint32 or len(offsets) == 0
            or offsets[0] != 0 or offsets[-1] != len(payload)
            or np.any(offsets[1:] < offsets[:-1])):
        raise ValueError(f'Invalid {payload_key} offsets')
    for start, end in zip(offsets[:-1], offsets[1:]):
        yield payload[int(start):int(end)].tobytes()


def summarize(path):
    path = Path(path)
    with np.load(path, allow_pickle=False) as archive:
        metadata = json.loads(str(archive['metadata_json']))
        if metadata.get('schema') != 3 or metadata.get('individual_dvs_events') is not False:
            raise ValueError('Unsupported evidence schema')
        event_counts = []
        polarities = np.zeros(2, np.uint64)
        for packet in packets(archive, 'dvs_zlib_bytes', 'dvs_zlib_offsets'):
            raw = zlib.decompress(packet)
            if len(raw) != GRID_BYTES:
                raise ValueError('Invalid DVS bin size')
            grid = np.frombuffer(raw, '<u4').reshape(GRID_SHAPE)
            totals = grid.sum(axis=(1, 2), dtype=np.uint64)
            polarities += totals
            event_counts.append(int(totals.sum()))
        jpeg_packets = list(packets(archive, 'ov_jpeg_bytes', 'ov_jpeg_offsets'))
        if any(not (packet.startswith(b'\xff\xd8') and packet.endswith(b'\xff\xd9'))
               for packet in jpeg_packets):
            raise ValueError('Invalid OV JPEG packet')
        frame_times = archive['ov_compositor_monotonic_s']
        bin_times = archive['dvs_dequeue_monotonic_s']
        landmarks = archive['ov_landmarks']
        if (len(event_counts) != len(bin_times)
                or len(archive['dvs_bin_vertical_flip']) != len(bin_times)
                or len(jpeg_packets) != len(frame_times)
                or len(jpeg_packets) != len(archive['ov_sequence'])
                or landmarks.shape != (len(jpeg_packets), 98, 2)
                or len(archive['ov_landmark_anchor_monotonic_s']) != len(jpeg_packets)):
            raise ValueError('Inconsistent evidence array lengths')
        batches, batch_sizes = np.unique(bin_times, return_counts=True)
        gaps = np.diff(batches)
        anchors = archive['ov_landmark_anchor_monotonic_s']
        anchor_age = frame_times[np.isfinite(anchors)] - anchors[np.isfinite(anchors)]
        raw_name = metadata.get('raw_event_file')
        raw_path = path.with_name(raw_name) if raw_name else None
        if raw_name and (raw_path.name != raw_name or not raw_name.endswith('.events.gz')):
            raise ValueError('Invalid raw event filename')
        raw_valid = None
        if raw_path and raw_path.exists():
            raw_bytes = 0
            with gzip.open(raw_path, 'rb') as raw_stream:
                while chunk := raw_stream.read(1024 * 1024):
                    raw_bytes += len(chunk)
            raw_valid = raw_bytes % 4 == 0
        return {
            'schema': metadata['schema'],
            'requested_s': metadata['duration_requested_s'],
            'waited_for_face': metadata['waited_for_face'],
            'truncated_by_size': metadata['truncated_by_size'],
            'dvs_bins': len(event_counts),
            'dvs_total_events': int(polarities.sum()),
            'dvs_polarity_totals': polarities.astype(int).tolist(),
            'dvs_events_per_bin_median': float(np.median(event_counts)) if event_counts else None,
            'dvs_first_dequeue_s': float(bin_times[0]) if len(bin_times) else None,
            'dvs_last_dequeue_s': float(bin_times[-1]) if len(bin_times) else None,
            'dvs_dequeue_batches': len(batches),
            'dvs_max_bins_same_dequeue': int(batch_sizes.max()) if len(batch_sizes) else 0,
            'dvs_median_gap_between_dequeues_ms': float(np.median(gaps) * 1000) if len(gaps) else None,
            'ov_frames': len(jpeg_packets),
            'ov_frames_with_landmarks': int(np.isfinite(landmarks).all(axis=(1, 2)).sum()),
            'ov_first_compositor_s': float(frame_times[0]) if len(frame_times) else None,
            'ov_last_compositor_s': float(frame_times[-1]) if len(frame_times) else None,
            'ov_median_landmark_anchor_age_ms': float(np.median(anchor_age) * 1000) if len(anchor_age) else None,
            'sensor_exposures_synchronized': False,
            'raw_event_file': raw_name,
            'raw_event_file_bytes': metadata.get('raw_event_file_bytes', 0),
            'raw_event_sidecar_present': bool(raw_path and raw_path.exists()),
            'raw_event_gzip_and_record_length_valid': raw_valid,
        }


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.archive), ensure_ascii=False, indent=2))

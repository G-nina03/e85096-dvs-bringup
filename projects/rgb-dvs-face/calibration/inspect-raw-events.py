"""Decode the recorded S5KRC1S 32-bit big-endian AER sensor packets.

Spatial decoding follows the project's dvsdecode.py and dvsview-rps-live.c.
The decoder's corrected display clock is not reconstructed here.
"""
import argparse
import gzip
import json
from pathlib import Path
import numpy as np


def decode(path):
    with gzip.open(path, 'rb') as source:
        payload = source.read(128 * 1024 * 1024 + 1)
    if len(payload) > 128 * 1024 * 1024 or len(payload) % 4:
        raise ValueError('Invalid or oversized 32-bit AER stream')
    words = np.frombuffer(payload, '>u4').astype(np.uint32)
    kinds = words >> 26
    is_column = kinds == 1
    latest = np.maximum.accumulate(np.where(is_column, np.arange(len(words)), 0))
    columns = (words[latest] & 0x7ff).astype(np.int32)
    group = ((words >> 31) != 0) & np.maximum.accumulate(is_column) & (columns < 960)
    selected, x = words[group], columns[group]
    offset, address = (selected >> 26) & 0x1f, (selected >> 18) & 0x7f
    counts = np.zeros((2, 720, 960), np.uint32)
    for second in (False, True):
        bits = (selected >> (8 if second else 0)) & 0xff
        rows = (address + (offset if second else 0)) * 8
        polarity = np.where(offset == 0, int(second),
                            (selected >> (17 if second else 16)) & 1)
        for bit in range(8):
            yy = rows + bit
            use = ((bits & (1 << bit)) != 0) & (yy < 720)
            np.add.at(counts, (polarity[use], yy[use], x[use]), 1)
    on, off = counts.sum(axis=(1, 2), dtype=np.uint64)
    known = (words == 0) | ((words >> 31) != 0) | np.isin(kinds, (1, 2, 3))
    return dict(format='S5KRC1S AER, 32-bit big endian sensor packets',
                format_verified_on_live_stream=True, decompressed_bytes=len(payload),
                packets=len(words), unknown_nonzero_packets=int(np.count_nonzero(~known)),
                records=int(on+off), on=int(on), off=int(off),
                columns_seen=int(len(np.unique(words[is_column] & 0x7ff))),
                sensor_timestamps_synchronized_to_rgb=False), counts


def summarize(path):
    return decode(path)[0]


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('recording', type=Path)
    parser.add_argument('--counts', type=Path)
    args = parser.parse_args()
    result, counts = decode(args.recording)
    if args.counts:
        np.savez_compressed(args.counts, polarity_counts=counts)
    print(json.dumps(result, ensure_ascii=False, indent=2))

"""A stats cache saved under a former Nunchaku address keeps its freshest record.

The repository moved from nunchaku-tech to nunchaku-ai to nunchux-ai. When
the GitHub API is rate limited, the cached records are written back as they
are, so dropping the freshest one would keep stale stats under the current
address.
"""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("scanner_under_test", Path(__file__).resolve().parent.parent / "scanner.py")
scanner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scanner)

TECH = 'https://github.com/nunchaku-tech/ComfyUI-nunchaku'
INTERMEDIATE = 'https://github.com/nunchaku-ai/ComfyUI-nunchaku'
CURRENT = 'https://github.com/nunchux-ai/ComfyUI-nunchaku'


def test_the_freshest_record_is_kept_under_the_current_address():
    migrate = scanner._migrate_former_nunchaku_stats

    stats = {CURRENT: {'cached_time': 100, 'stars': 1}, TECH: {'cached_time': 200, 'stars': 2}}
    assert migrate(stats) == {CURRENT: {'cached_time': 200, 'stars': 2}}

    stats = {TECH: {'cached_time': 100, 'stars': 1}, INTERMEDIATE: {'cached_time': 300, 'stars': 3}}
    assert migrate(stats) == {CURRENT: {'cached_time': 300, 'stars': 3}}

    stats = {TECH: {'cached_time': 300, 'stars': 3}, INTERMEDIATE: {'cached_time': 100, 'stars': 1}}
    assert migrate(stats) == {CURRENT: {'cached_time': 300, 'stars': 3}}

    stats = {CURRENT: {'cached_time': 300, 'stars': 3}, INTERMEDIATE: {'cached_time': 100, 'stars': 1}}
    assert migrate(stats) == {CURRENT: {'cached_time': 300, 'stars': 3}}

    stats = {TECH: {'cached_time': 100, 'stars': 1}}
    assert migrate(stats) == {CURRENT: {'cached_time': 100, 'stars': 1}}

    stats = {TECH: {'stars': 1}, CURRENT: {'cached_time': 5, 'stars': 2}}
    assert migrate(stats) == {CURRENT: {'cached_time': 5, 'stars': 2}}

    stats = {CURRENT: {'cached_time': 100, 'stars': 1}}
    assert migrate(stats) == {CURRENT: {'cached_time': 100, 'stars': 1}}

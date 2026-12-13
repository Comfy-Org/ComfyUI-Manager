"""Stars and Last Update of a nodepack that github-stats.json does not have, through the real populate_github_stats."""

import json
from pathlib import Path

import pytest

from js_lift import NODE, JsSource, run_node
from test_flagged_nodepack_policy import run

JS = JsSource(Path(__file__).resolve().parent.parent / "js")
MANAGER = "custom-nodes-manager.js"


@pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")
def test_registry_stars_do_not_rank_a_nodepack():
    rows = [
        {"title": "registry-old", "install_type": "cnr", "stars": 150000, "last_update": "2025-01-01 00:00:00"},
        {"title": "listed-few", "install_type": "git-clone", "stars": 5, "last_update": "2025-01-01 00:00:00"},
        {"title": "registry-new", "install_type": "cnr", "stars": 1, "last_update": "2026-01-01 00:00:00"},
        {"title": "listed-many", "install_type": "git-clone", "stars": 900, "last_update": "2025-01-01 00:00:00"},
    ]
    shown = run_node("""
const rows_values = %s;
%s
const leven = () => 1;
const manager = {
    keywords: 'pack',
    grid: {options: {highlightKeywords: {highlightKey: 'hl_', textKey: 'text_'}}},
%s
};
const score = (install_type, stars) => manager.calculateSortScore(
    {install_type, stars, title: 'pack', hl_title: true}, ['title']);
console.log(JSON.stringify({
    order: rows_values.map(row => row.title),
    registry: [score('cnr', 0), score('cnr', 150000)],
    listed: [score('git-clone', 0), score('git-clone', 150000)],
}));
""" % (
        json.dumps(rows),
        JS.lift_span(MANAGER, "rows_values.sort((a, b) => {", "\n\t\t});"),
        JS.lift_span(MANAGER, "\tcalculateSortScore(rowItem, searchableColumns) {", "\t\treturn 1 / distance;\n\t}"),
    ))
    assert shown["order"] == ["listed-many", "listed-few", "registry-new", "registry-old"]
    assert shown["registry"][0] == shown["registry"][1]
    assert shown["listed"][0] < shown["listed"][1]


def test_a_row_without_github_stats_falls_back_to_the_registry():
    data = run('''
manager.reload = AsyncMock()
core.flag_invalid_installation = lambda *a, **k: None
def cnr(pack, **fields):
    manager.cnr_map[pack] = {'id': pack, 'name': pack, 'publisher': {'name': 'p'},
                             'latest_version': {'version': '2.0.0', 'createdAt': '2026-11-24T23:23:26.498586Z'}, **fields}
cnr('registry-only', github_stars=27)
cnr('zero-stars', github_stars=0)
cnr('no-version', github_stars=3, latest_version={'version': 'nightly'})
cnr('old-cache', latest_version={'version': '2.0.0'})
cnr('listed', github_stars=1)
cnr('same-name', github_stars=99)
manager.repo_cnr_map = {'https://github.com/a/listed': manager.cnr_map['listed']}
manager.get_cnr_by_repo = manager.repo_cnr_map.get
listed = {'reference': 'https://github.com/a/listed', 'files': ['https://github.com/a/listed']}
manager.get_custom_nodes = AsyncMock(return_value=core.NormalizedKeyDict())
rows = manager.get_custom_nodes.return_value
rows['listed'] = listed
asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))
# not in the registry, and named like a nodepack that is
rows['Same-Name'] = {'reference': 'https://github.com/b/Same-Name', 'version': 'unknown'}
core.populate_github_stats(rows, {'https://github.com/a/listed': {
    'stars': 500, 'last_update': '2025-01-01 00:00:00', 'author_account_age_days': 900}})
print(json.dumps({k: [v['stars'], v['last_update'], v['trust']] for k, v in rows.items()}))
''')
    assert data.pop('listed') == [500, '2025-01-01 00:00:00', True]
    assert data.pop('Same-Name') == [-1, -1, False]
    data.pop('same-name')
    assert data == {
        'registry-only': [27, '2026-11-24 23:23:26', False],
        'zero-stars': [0, '2026-11-24 23:23:26', False],
        'no-version': [3, -1, False],
        'old-cache': [-1, -1, False],
    }

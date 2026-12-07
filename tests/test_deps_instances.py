"""Two instances of a shared node type with different recorded identities
must both appear in the workflow's dependencies.

`extract_nodes` used to keep one property record per node type, so the last
instance's identity overwrote the first one's and only one of the two
dependencies was reported (CodeRabbit on PR #3658). Each distinct record is
now resolved and the extensions deduplicated.
"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

from manager_test_utils import load_manager_util

ADHERENCE = "https://github.com/regiellis/ComfyUI-SDXL-Adherence"
TWRI = "https://github.com/twri/sdxl_prompt_styler"

EXT_MAP = {
    # the wrong pack first: the map order must not decide
    ADHERENCE: [["SDXLPromptStyler", "Other"], {}],
    TWRI: [["SDXLPromptStyler", "RealOne"], {}],
    "https://github.com/comfyanonymous/ComfyUI": [["KSampler", "Note"], {}],
}


GLOB_DIR = Path(__file__).resolve().parent.parent / "glob"


@pytest.fixture
def extract(tmp_path):
    if str(GLOB_DIR) not in sys.path:
        sys.path.insert(0, str(GLOB_DIR))
    import manager_core as core

    core.manager_util = load_manager_util()
    core.manager_util.comfyui_manager_path = str(tmp_path)
    (tmp_path / "extension-node-map.json").write_text(json.dumps(EXT_MAP), encoding="utf-8")

    def run(workflow):
        path = tmp_path / "wf.json"
        path.write_text(json.dumps(workflow), encoding="utf-8")
        return asyncio.run(core.extract_nodes_from_workflow(str(path), mode="local"))

    return run


def test_two_instances_with_different_identities_report_both_packs(extract):
    workflow = {"nodes": [
        {"type": "SDXLPromptStyler", "properties": {"cnr_id": "sdxl_prompt_styler", "aux_id": "twri/sdxl_prompt_styler"}},
        {"type": "SDXLPromptStyler", "properties": {"cnr_id": "sdxl_prompt_styler", "aux_id": "regiellis/ComfyUI-SDXL-Adherence"}},
    ]}
    used, unknown = extract(workflow)
    assert used == {TWRI, ADHERENCE}
    assert unknown == set()


def test_repeated_instances_with_one_identity_report_one_pack(extract):
    """Deduplication: repeated identical records still produce one dependency."""
    workflow = {"nodes": [
        {"type": "SDXLPromptStyler", "properties": {"cnr_id": "sdxl_prompt_styler", "aux_id": "twri/sdxl_prompt_styler"}},
        {"type": "SDXLPromptStyler", "properties": {"cnr_id": "sdxl_prompt_styler", "aux_id": "twri/sdxl_prompt_styler"}},
    ]}
    used, unknown = extract(workflow)
    assert used == {TWRI}


def test_unidentified_instance_still_resolves_by_map_order(extract):
    workflow = {"nodes": [
        {"type": "SDXLPromptStyler", "properties": {}},
        {"type": "SDXLPromptStyler", "properties": {"aux_id": "twri/sdxl_prompt_styler"}},
    ]}
    used, unknown = extract(workflow)
    # the recorded identity wins for its instance; the unidentified one keeps
    # the map-order candidate, which is also ADHERENCE here
    assert used == {TWRI, ADHERENCE}


def test_cnr_id_of_a_registry_repository_that_ends_in_dot_git(extract, monkeypatch):
    monkeypatch.setattr(sys.modules["manager_core"].unified_manager, "cnr_map", {"sdxl_prompt_styler": {"repository": TWRI + ".git"}})
    workflow = {"nodes": [{"type": "SDXLPromptStyler", "properties": {"cnr_id": "sdxl_prompt_styler"}}]}
    used, unknown = extract(workflow)
    assert used == {TWRI}
    assert unknown == set()


def test_property_that_is_no_text_is_no_identity(extract, monkeypatch):
    monkeypatch.setattr(sys.modules["manager_core"].unified_manager, "cnr_map", {"sdxl_prompt_styler": {"repository": TWRI}})
    workflow = {"nodes": [{"type": "SDXLPromptStyler", "properties": {"cnr_id": ["sdxl_prompt_styler"], "aux_id": {"twri": "sdxl_prompt_styler"}}}]}
    used, unknown = extract(workflow)
    assert used == {ADHERENCE}
    assert unknown == set()

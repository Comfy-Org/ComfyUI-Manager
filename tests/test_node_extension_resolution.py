"""The workflow's own node properties must disambiguate shared node types.

Several packs can register the same node type; `extract_nodes_from_workflow`
used to take whichever pack the extension-node-map listed first, so a workflow
built with twri/sdxl_prompt_styler was attributed to a different pack that
also declares `SDXLPromptStyler` (issue #2666). The workflow records where
each node came from in the node's properties (`aux_id` / `cnr_id`), and the
resolver now prefers the candidate that matches.
"""

import ast
import importlib.util
import re

import pytest

from manager_test_utils import GLOB_DIR


@pytest.fixture
def resolvers():
    """Compile the resolution helpers from the real manager_core source."""
    path = GLOB_DIR / "manager_core.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {"_repository_key", "prefer_recorded_extension", "resolve_node_extension"}
    functions = [node for node in tree.body
                 if isinstance(node, ast.FunctionDef) and node.name in names]
    assert len(functions) == len(names), "resolution helpers not found in manager_core"
    spec = importlib.util.spec_from_file_location("_git_utils_under_test", GLOB_DIR / "git_utils.py")
    git_utils = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(git_utils)
    namespace = {"re": re, "git_utils": git_utils}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


TWRI = "https://github.com/twri/sdxl_prompt_styler"
ADHERENCE = "https://github.com/regiellis/ComfyUI-SDXL-Adherence"


def test_recorded_aux_id_wins_over_map_order(resolvers):
    """The case from issue #2666: both packs declare SDXLPromptStyler, and the
    map lists the wrong one first."""
    candidates = [ADHERENCE, TWRI]
    assert resolvers["prefer_recorded_extension"](candidates, {"aux_id": "twri/sdxl_prompt_styler"}) == [TWRI]


def test_map_order_kept_without_a_record(resolvers):
    candidates = [ADHERENCE, TWRI]
    assert resolvers["prefer_recorded_extension"](candidates, {}) == candidates
    assert resolvers["prefer_recorded_extension"](candidates, None) == candidates


def test_recorded_aux_id_is_case_and_slash_tolerant(resolvers):
    """Competing candidates, wrong one first: the mixed-case, trailing-slash
    record still wins."""
    candidates = [ADHERENCE, "https://github.com/Twri/SDXL_Prompt_Styler/"]
    assert resolvers["prefer_recorded_extension"](candidates, {"aux_id": "twri/sdxl_prompt_styler"}) == [
        "https://github.com/Twri/SDXL_Prompt_Styler/"
    ]


def test_recorded_cnr_id_resolves_through_the_registry_map(resolvers):
    """A node saved with only `cnr_id` (the frontend writes `aux_id` only when
    there is no registry id) resolves through the CNR map's repository."""
    cnr_map = {"sdxl_prompt_styler": {"name": "SDXL Prompt Styler", "repository": "https://github.com/twri/sdxl_prompt_styler"}}
    candidates = [ADHERENCE, TWRI]
    assert resolvers["prefer_recorded_extension"](candidates, {"cnr_id": "sdxl_prompt_styler"}, cnr_map) == [TWRI]


def test_recorded_cnr_id_wins_over_a_recorded_aux_id(resolvers):
    cnr_map = {"sdxl_prompt_styler": {"repository": TWRI}}
    candidates = [ADHERENCE, TWRI]
    props = {"cnr_id": "sdxl_prompt_styler", "aux_id": "regiellis/ComfyUI-SDXL-Adherence"}
    assert resolvers["prefer_recorded_extension"](candidates, props, cnr_map) == [TWRI]


def test_registry_repository_that_ends_in_dot_git_is_the_candidate(resolvers):
    cnr_map = {"sdxl_prompt_styler": {"repository": "https://github.com/twri/sdxl_prompt_styler.git"}}
    candidates = [ADHERENCE, TWRI]
    assert resolvers["prefer_recorded_extension"](candidates, {"cnr_id": "sdxl_prompt_styler"}, cnr_map) == [TWRI]


def test_candidate_that_ends_in_dot_git_is_the_recorded_repository(resolvers):
    candidates = [ADHERENCE, TWRI + ".git"]
    cnr_map = {"sdxl_prompt_styler": {"repository": TWRI}}
    assert resolvers["prefer_recorded_extension"](candidates, {"aux_id": "twri/sdxl_prompt_styler"}) == [TWRI + ".git"]
    assert resolvers["prefer_recorded_extension"](candidates, {"cnr_id": "sdxl_prompt_styler"}, cnr_map) == [TWRI + ".git"]


def test_registry_repository_written_another_way_is_the_candidate_and_a_folder_of_it_is_not(resolvers):
    candidates = [ADHERENCE, "https://github.com/zz-owner/zz-mono"]
    cnr_map = {"zz-root": {"repository": "git@github.com:zz-owner/zz-mono.git"},
               "zz-folder": {"repository": "https://github.com/zz-owner/zz-mono/tree/main/nodes/zz-folder"}}
    assert resolvers["prefer_recorded_extension"](candidates, {"cnr_id": "zz-root"}, cnr_map) == ["https://github.com/zz-owner/zz-mono"]
    assert resolvers["prefer_recorded_extension"](candidates, {"cnr_id": "zz-folder"}, cnr_map) == candidates


def test_recorded_cnr_id_without_map_entry_keeps_map_order(resolvers):
    cnr_map = {"other_pack": {"repository": "https://github.com/other/pack"}}
    candidates = [ADHERENCE, TWRI]
    assert resolvers["prefer_recorded_extension"](candidates, {"cnr_id": "sdxl_prompt_styler"}, cnr_map) == candidates


def test_single_candidate_is_returned_untouched(resolvers):
    candidates = [ADHERENCE]
    assert resolvers["prefer_recorded_extension"](candidates, {"aux_id": "twri/sdxl_prompt_styler"}) == candidates


def test_resolve_node_extension_preemption_first(resolvers):
    preemption = {"SDXLPromptStyler": "https://github.com/comfyanonymous/ComfyUI"}
    assert resolvers["resolve_node_extension"](
        "SDXLPromptStyler", {"aux_id": "twri/sdxl_prompt_styler"}, {}, preemption, []
    ) == "https://github.com/comfyanonymous/ComfyUI"


def test_resolve_node_extension_pattern_fallback(resolvers):
    rext_map = {"SomeOtherType": [TWRI]}
    patterns = [(r"^KSampler.*", ADHERENCE)]
    assert resolvers["resolve_node_extension"](
        "KSamplerAdvanced", {}, rext_map, {}, patterns
    ) == ADHERENCE


def test_resolve_node_extension_unknown_type(resolvers):
    assert resolvers["resolve_node_extension"](
        "NoSuchType", {}, {}, {}, []
    ) is None

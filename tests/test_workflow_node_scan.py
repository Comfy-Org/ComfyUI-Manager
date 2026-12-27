"""What `/customnode/get_node_types_in_workflows` answers about the saved workflows.

Each case runs the real handler of `glob/manager_server.py` on workflow files in a folder of its own.
"""
import ast
import asyncio
import builtins
import codecs
import gc
import glob
import json
import logging
import os
import traceback
import warnings
from types import SimpleNamespace

import pytest
from aiohttp import web

from test_json_body_content_type import functions

SUBGRAPH, NESTED_SUBGRAPH = "5eb5cfa6-f140-40b7-0000-000000000001", "5eb5cfa6-f140-40b7-0000-000000000002"


def open_as_on_windows(file, mode="r", *args, encoding=None, **options):
    if "b" not in mode and encoding is None:
        encoding = "cp1252"
    return builtins.open(file, mode, *args, encoding=encoding, **options)


def node(number, kind, nodepack):
    return {"id": number, "type": kind, "properties": {"cnr_id": nodepack}}


def subgraph_node(number, subgraph):
    return {"id": number, "type": subgraph, "properties": {}}


def in_any_order(nodes):
    return sorted(nodes, key=lambda found: json.dumps(found, sort_keys=True))


def scan(folder, workflows):
    """The node types that are answered for each workflow file."""
    saved = folder / "default" / "workflows"
    saved.mkdir(parents=True)
    for name, workflow in workflows.items():
        (saved / name).write_bytes(workflow if isinstance(workflow, bytes) else json.dumps(workflow).encode("utf-8"))
    routes = web.RouteTableDef()
    namespace = {
        "web": web, "os": os, "json": json, "glob": glob, "logging": logging, "traceback": traceback,
        "open": open_as_on_windows, "routes": routes,
        "folder_paths": SimpleNamespace(get_user_directory=lambda: str(folder)),
        "PromptServer": SimpleNamespace(instance=SimpleNamespace(
            routes=routes, user_manager=SimpleNamespace(get_request_user_id=lambda request: "default")))}
    defined = list(functions("manager_server.py").values())
    exec(compile(ast.Module(body=defined, type_ignores=[]), "manager_server.py", "exec"), namespace)
    response = asyncio.run(namespace["get_node_types_in_workflows"](None))
    assert response.status == 200
    return {answer["workflow_file_name"]: in_any_order(answer["node_types"]) for answer in json.loads(response.text)}


def test_the_nodes_inside_a_subgraph_and_inside_a_subgraph_of_it_are_answered(tmp_path):
    workflow = {
        "nodes": [node(1, "KSampler", "comfy-core"), subgraph_node(2, SUBGRAPH)],
        "definitions": {"subgraphs": [
            {"id": SUBGRAPH, "nodes": [node(10, "UnetLoaderGGUF", "comfyui-gguf"), subgraph_node(11, NESTED_SUBGRAPH)]},
            {"id": NESTED_SUBGRAPH, "nodes": [node(20, "ImageResizeKJv2", "comfyui-kjnodes")]}]}}

    assert scan(tmp_path, {"subgraph.json": workflow}) == {"subgraph.json": in_any_order([
        {"type": "KSampler", "cnr_id": "comfy-core"},
        {"type": "UnetLoaderGGUF", "cnr_id": "comfyui-gguf"},
        {"type": "ImageResizeKJv2", "cnr_id": "comfyui-kjnodes"}])}


def test_a_subgraph_that_holds_itself_is_answered_once(tmp_path):
    workflow = {
        "nodes": [subgraph_node(1, SUBGRAPH)],
        "definitions": {"subgraphs": [
            {"id": SUBGRAPH, "nodes": [node(10, "UnetLoaderGGUF", "comfyui-gguf"), subgraph_node(11, SUBGRAPH)]}]}}

    assert scan(tmp_path, {"holds_itself.json": workflow}) == {
        "holds_itself.json": [{"type": "UnetLoaderGGUF", "cnr_id": "comfyui-gguf"}]}


def test_a_workflow_with_a_node_that_is_not_an_object_is_answered_without_that_node(tmp_path):
    workflow = {"nodes": [None, node(1, "KSampler", "comfy-core"), node(2, "VHS_VideoCombine", "comfyui-videohelpersuite")]}

    assert scan(tmp_path, {"null_node.json": workflow}) == {"null_node.json": in_any_order([
        {"type": "KSampler", "cnr_id": "comfy-core"},
        {"type": "VHS_VideoCombine", "cnr_id": "comfyui-videohelpersuite"}])}


def test_a_type_or_a_cnr_id_that_is_not_text_is_left_out(tmp_path):
    workflow = {"nodes": [{"id": 1, "type": "Foo", "properties": {"cnr_id": 5}},
                          {"id": 2, "type": ["x"], "properties": {"cnr_id": "comfyui-x"}}]}

    assert scan(tmp_path, {"odd_values.json": workflow}) == {"odd_values.json": [{"type": "Foo"}]}


@pytest.mark.parametrize("byte_order_mark", [b"", codecs.BOM_UTF8])
def test_a_workflow_is_read_as_utf8_whatever_the_default_encoding_is(tmp_path, byte_order_mark):
    workflow = {"extra": {"title": "Łukasz ✨ 中文 “quote”"}, "nodes": [node(1, "WanVideoSampler", "comfyui-wanvideowrapper")]}
    saved = byte_order_mark + json.dumps(workflow, ensure_ascii=False).encode("utf-8")

    assert scan(tmp_path, {"non_ascii.json": saved}) == {
        "non_ascii.json": [{"type": "WanVideoSampler", "cnr_id": "comfyui-wanvideowrapper"}]}


def test_no_workflow_file_is_left_for_the_garbage_collector_to_close(tmp_path):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        answered = scan(tmp_path, {"read.json": {"nodes": [node(1, "KSampler", "comfy-core")]}, "not_json.json": b"{"})
        gc.collect()

    assert set(answered) == {"read.json"}
    assert [str(warning.message) for warning in caught if str(tmp_path) in str(warning.message)] == []

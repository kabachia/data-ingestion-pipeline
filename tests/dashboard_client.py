"""Helpers to drive the dashboard's callbacks over HTTP, as a browser would."""

from __future__ import annotations

import json


def login(client, username: str, password: str):
    return client.post("/login", data={"username": username, "password": password})


def render(client, pathname: str, *, start=None, end=None, intakes=None, programs=None,
           theme="light"):  # fmt: skip
    """Call the page callback and return the rendered component tree (as JSON-able dicts)."""
    inputs = [
        {"id": "url", "property": "pathname", "value": pathname},
        {"id": "dates", "property": "start_date", "value": start},
        {"id": "dates", "property": "end_date", "value": end},
        {"id": "intakes", "property": "value", "value": intakes or []},
        {"id": "programs", "property": "value", "value": programs or []},
        {"id": "theme", "property": "data", "value": theme},
    ]
    response = client.post(
        "/dashboard/_dash-update-component",
        json={
            "output": "page.children",
            "outputs": {"id": "page", "property": "children"},
            "inputs": inputs,
            "changedPropIds": ["url.pathname"],
            "state": [],
        },
    )
    return response


def page_children(response) -> list:
    return response.get_json()["response"]["page"]["children"]


def texts(tree) -> list[str]:
    """Every string in a rendered component tree, in order."""
    found: list[str] = []

    def walk(node):
        if isinstance(node, str):
            found.append(node)
        elif isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            props = node.get("props", node)
            for key in ("children", "label", "value"):
                if key in props:
                    walk(props[key])

    walk(tree)
    return found


def graphs(tree) -> list[dict]:
    """The Plotly figures in a rendered tree."""
    return [node["props"]["figure"] for node in _nodes(tree) if node.get("type") == "Graph"]


def _nodes(tree):
    if isinstance(tree, list):
        for item in tree:
            yield from _nodes(item)
    elif isinstance(tree, dict) and "type" in tree:
        yield tree
        children = tree.get("props", {}).get("children")
        if children is not None:
            yield from _nodes(children)


def as_json(tree) -> str:
    return json.dumps(tree)


def values(array) -> list:
    """A Plotly data array as a list. Plotly sends numeric arrays as base64 binary
    ({"dtype": "f8", "bdata": "..."}) rather than JSON lists."""
    if isinstance(array, dict) and "bdata" in array:
        import base64

        import numpy as np

        decoded = np.frombuffer(base64.b64decode(array["bdata"]), dtype=array["dtype"])
        return decoded.reshape(array["shape"]).tolist() if "shape" in array else decoded.tolist()
    return list(array)

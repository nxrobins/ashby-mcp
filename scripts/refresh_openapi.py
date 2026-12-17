"""Keep the server's paths and every schema they reference, including nested cycles."""

import json
import sys
from pathlib import Path

from ashby.tools import ROUTES


def snapshot(source: dict) -> dict:
    endpoints = {route.endpoint for route in ROUTES.values() if route.endpoint}
    paths = {path: source["paths"][path] for path in sorted(endpoints)}
    components = source["components"]
    schemas = {}

    def visit(node):
        if isinstance(node, list):
            for item in node:
                visit(item)
        if isinstance(node, dict):
            if ref := node.get("$ref"):
                if not ref.startswith("#/components/schemas/"):
                    raise ValueError(f"Unsupported OpenAPI reference {ref}")
                name = ref.split("/")[3]
                if name not in schemas:
                    schemas[name] = components["schemas"][name]
                    visit(schemas[name])
            for value in node.values():
                visit(value)

    visit(paths)
    return {
        **{key: source[key] for key in ("openapi", "info", "servers", "security")},
        "paths": paths,
        "components": {
            "schemas": dict(sorted(schemas.items())),
            "securitySchemes": components["securitySchemes"],
        },
    }


if __name__ == "__main__":
    spec = snapshot(json.loads(Path(sys.argv[1]).read_bytes()))
    output = Path(__file__).resolve().parents[1] / "openapi.json"
    output.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

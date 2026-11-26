from __future__ import annotations

import importlib
import sys
import types
import unittest
from unittest.mock import patch


def _install_tool_dependency_stubs() -> None:
    agno_module = types.ModuleType("agno")
    agno_tools_module = types.ModuleType("agno.tools")

    def tool(*args, **kwargs):
        def decorator(func):
            return func

        return decorator

    agno_tools_module.tool = tool
    agno_module.tools = agno_tools_module
    sys.modules.setdefault("agno", agno_module)
    sys.modules.setdefault("agno.tools", agno_tools_module)

    mp_api_module = types.ModuleType("mp_api")
    mp_api_client_module = types.ModuleType("mp_api.client")

    class MPRester:
        def __init__(self, *args, **kwargs) -> None:
            pass

    mp_api_client_module.MPRester = MPRester
    mp_api_module.client = mp_api_client_module
    sys.modules.setdefault("mp_api", mp_api_module)
    sys.modules.setdefault("mp_api.client", mp_api_client_module)

    pymatgen_module = types.ModuleType("pymatgen")
    symmetry_module = types.ModuleType("pymatgen.symmetry")
    analyzer_module = types.ModuleType("pymatgen.symmetry.analyzer")

    class SpacegroupAnalyzer:
        def __init__(self, *args, **kwargs) -> None:
            pass

    analyzer_module.SpacegroupAnalyzer = SpacegroupAnalyzer
    symmetry_module.analyzer = analyzer_module
    pymatgen_module.symmetry = symmetry_module
    sys.modules.setdefault("pymatgen", pymatgen_module)
    sys.modules.setdefault("pymatgen.symmetry", symmetry_module)
    sys.modules.setdefault("pymatgen.symmetry.analyzer", analyzer_module)


class ToolsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _install_tool_dependency_stubs()
        cls.tools = importlib.import_module("core.tools")

    def test_execute_openai_tool_requires_identifier(self) -> None:
        self.assertEqual(
            self.tools.execute_openai_tool("get_mp_structure", {"identifier": "   "}),
            {"error": "identifier is required"},
        )

    def test_execute_openai_tool_unknown_tool(self) -> None:
        self.assertEqual(
            self.tools.execute_openai_tool("missing_tool", {}),
            {"error": "Unknown tool: missing_tool"},
        )

    def test_render_with_mcp_respects_gateway_disabled_flag(self) -> None:
        with patch.object(self.tools, "MCP_TOOL_GATEWAY_ENABLED", False):
            self.assertEqual(
                self.tools.execute_openai_tool(
                    "render_with_mcp",
                    {"intent": "dos", "input_type": "file", "file_id": "file_1"},
                ),
                {"error": "MCP tool gateway is disabled."},
            )

    def test_render_intents_follow_route_table(self) -> None:
        self.assertEqual(set(self.tools.MCP_RENDER_INTENTS), {"3dgs", *self.tools.ROUTE_TABLE})

    def test_render_visualizations_builds_ordered_compare_presentation(self) -> None:
        def fake_render(arguments):
            file_id = arguments["file_id"]
            return {
                "id": f"artifact-{file_id}",
                "kind": "mcp_visualization",
                "title": "结构可视化",
                "intent": arguments["intent"],
                "display": "iframe",
                "render_url": f"https://viewer.test/{file_id}",
                "source_file_id": file_id,
                "source_filename": f"{file_id}.cif",
            }

        with patch.object(self.tools, "_execute_render_with_mcp", side_effect=fake_render):
            result = self.tools.execute_openai_tool(
                "render_visualizations",
                {
                    "mode": "compare",
                    "title": "Si 与 Ge 结构对比",
                    "items": [
                        {"file_id": "si", "intent": "structure", "label": "Si"},
                        {"file_id": "ge", "intent": "structure", "label": "Ge"},
                    ],
                },
            )

        self.assertEqual(result["kind"], "visualization_group")
        self.assertEqual([item["source_file_id"] for item in result["artifacts"]], ["si", "ge"])
        self.assertEqual(result["presentation"]["mode"], "compare")
        self.assertEqual(
            [item["artifact_id"] for item in result["presentation"]["items"]],
            ["artifact-si", "artifact-ge"],
        )

    def test_render_visualizations_rejects_invalid_compare_plan(self) -> None:
        result = self.tools.execute_openai_tool(
            "render_visualizations",
            {
                "mode": "compare",
                "title": "无效对比",
                "items": [
                    {"file_id": "same", "intent": "structure", "label": "A"},
                    {"file_id": "same", "intent": "xrd", "label": "B"},
                ],
            },
        )

        self.assertIn("same render intent", result["error"])

    def test_render_with_mcp_routes_3dgs_from_file_metadata(self) -> None:
        upload_store = types.SimpleNamespace(
            get_file_metadata=lambda file_id: {
                "file_id": file_id,
                "filename": "mp-1661648_LiFePO4.cif",
                "extension": ".cif",
            }
        )
        three_dgs_client = types.SimpleNamespace(
            create_render=lambda filename, **kwargs: {
                "render_url": "http://viewer.test/3dgs?token=secret",
                "created_at": 10.0,
                "expires_at": 610.0,
            }
        )

        def import_dependency(name: str):
            if name == "core.upload_store":
                return upload_store
            if name == "core.3dgs_mcp_client":
                return three_dgs_client
            raise ImportError(name)

        with (
            patch.object(self.tools, "THREEDGS_MCP_ENABLED", True),
            patch.object(self.tools, "import_module", side_effect=import_dependency),
        ):
            result = self.tools.execute_openai_tool(
                "render_with_mcp",
                {"intent": "3dgs", "input_type": "file", "file_id": "file-1"},
            )

        self.assertEqual(result["intent"], "3dgs")
        self.assertEqual(result["provider"], "local-3dgs-mcp")
        self.assertEqual(result["tool"], "3dgs.create_render")
        self.assertEqual(result["render_url"], "http://viewer.test/3dgs?token=secret")
        self.assertEqual(result["source_file_id"], "file-1")

    def test_mcp_artifact_metadata_reads_nested_rpc_payload(self) -> None:
        payload = {
            "jsonrpc": "2.0",
            "id": "1",
            "result": {
                "structuredContent": {
                    "render_url": "https://view.test/a",
                    "expires_at": 123.0,
                    "warnings": ["slow render"],
                }
            },
        }

        self.assertEqual(
            self.tools._mcp_artifact_metadata(payload),
            {"expires_at": 123.0, "warnings": ["slow render"]},
        )

    def test_search_results_are_cached_by_query_parameters(self) -> None:
        class FakeSymmetry:
            symbol = "Fm-3m"

        class FakeDoc:
            material_id = "mp-1"
            formula_pretty = "Si"
            band_gap = 1.23
            symmetry = FakeSymmetry()

        class FakeSummary:
            def __init__(self) -> None:
                self.calls = 0

            def search(self, **kwargs):
                self.calls += 1
                return [FakeDoc()]

        class FakeMPRester:
            def __init__(self) -> None:
                self.materials = types.SimpleNamespace(summary=FakeSummary())

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb) -> None:
                return None

        fake_mpr = FakeMPRester()
        self.tools._MP_SEARCH_CACHE.clear()
        self.tools._MP_BLOCKED_UNTIL = 0.0
        self.tools._MP_LAST_REQUEST_AT = 0.0

        with (
            patch.object(self.tools, "MP_API_KEY", "test-key"),
            patch.object(self.tools, "MPRester", return_value=fake_mpr),
            patch.object(self.tools, "_wait_for_mp_rate_limit"),
        ):
            first = self.tools.search_materials_by_criteria_raw(elements=["Si"], max_results=5)
            second = self.tools.search_materials_by_criteria_raw(elements=["Si"], max_results=5)

        self.assertTrue(first["ok"])
        self.assertTrue(second["ok"])
        self.assertEqual(second["source"], "search_cache")
        self.assertEqual(fake_mpr.materials.summary.calls, 1)

    def test_mp_block_error_opens_circuit_breaker(self) -> None:
        block_message = (
            "Your IP address or ASN has been temporarily blocked "
            "from accessing all MP services."
        )

        class BlockingSummary:
            def search(self, **kwargs):
                raise RuntimeError(block_message)

        class BlockingMPRester:
            def __init__(self) -> None:
                self.materials = types.SimpleNamespace(summary=BlockingSummary())

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb) -> None:
                return None

        self.tools._MP_SEARCH_CACHE.clear()
        self.tools._MP_BLOCKED_UNTIL = 0.0
        self.tools._MP_LAST_REQUEST_AT = 0.0

        with (
            patch.object(self.tools, "MP_API_KEY", "test-key"),
            patch.object(self.tools, "MPRester", return_value=BlockingMPRester()) as mpr,
            patch.object(self.tools, "_wait_for_mp_rate_limit"),
        ):
            first = self.tools.search_materials_by_criteria_raw(elements=["Li"], max_results=5)
            second = self.tools.search_materials_by_criteria_raw(elements=["Fe"], max_results=5)

        self.assertFalse(first["ok"])
        self.assertIn("Materials Project", first["error"])
        self.assertFalse(second["ok"])
        self.assertIn("已临时熔断", second["error"])
        self.assertEqual(mpr.call_count, 1)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from pathlib import Path
from textwrap import dedent
from typing import Any

from config.settings import WORKFLOW_MAX_PARALLEL_TOOLS
from core.llm_client import LLMClientError, create_chat_completion
from core.processor import get_cif_info
from core.tools import OPENAI_TOOL_SPECS, execute_openai_tool
from core.workflow_types import ErrorCode, StepResult, StepStatus, WorkflowContext


SYSTEM_PROMPT = dedent(
    """
    你是材料科学助手。默认使用中文回答，面向材料科学研究场景。

    你可以使用材料查询、文件理解和可视化工具。材料查询的两个核心工具是：
    1. `search_materials_by_criteria`：用于模糊检索、筛选候选材料。
    2. `get_mp_structure`：用于按 mp-id 或精确化学式获取具体结构详情。

    工具使用规则：
    - 用户明确给出 mp-id 或精确化学式，并要求结构、晶体、空间群、CIF、配位环境等信息时，优先调用 `get_mp_structure`。
    - 用户是在做筛选、搜索、条件检索时，调用 `search_materials_by_criteria`。
    - 不要伪造 Materials Project 数据；必须基于工具返回结果作答。
    - 如结构工具已经返回具体材料，最终答案中必须明确包含该材料的 formula 和 mp_id。
    - 不要输出原始 CIF 正文，不要输出 ` ```cif ` 代码块，不要逐行转抄工具返回的原始字段。
    - 最终回答必须是整理后的自然语言说明，而不是原始数据转储。
    """
).strip()

SYSTEM_PROMPT = (
    SYSTEM_PROMPT
    + "\n\n"
    + dedent(
        """
        MCP 可视化工具约束：
        - 当用户要求可视化上传文件、绘制 DOS/XRD/相图/结构时，优先使用 `render_visualizations`。
        - 只需一个主要视图时选择 mode="single"；明确比较两个同类结果时选择 mode="compare"；需要 2 到 4 个互补视图时选择 mode="gallery"。
        - compare 必须恰好包含两个不同文件，并使用相同 intent；不同类型的图使用 gallery。
        - 当用户明确要求 3DGS、3D Gaussian Splatting 或高斯泼溅可视化时，item intent 使用 "3dgs"。
        - 一张图足以回答时不要生成额外视图；一次最多生成 4 张图。
        - 只能传入上下文中列出的 `file_id`，不得虚构文件。
        - 不要编造或输出 MCP server 名称、远程 tool 名称、本地路径、base64 内容或 API key。
        - `render_with_mcp` 是兼容旧流程的单图工具；新规划优先使用 `render_visualizations`。
        - 如果多个 `.txt`/`.dat` 文件用途不明确，先要求用户澄清 DOS 或 XRD。
        - PDF/DOC/JPG/PNG 第一版不直接调用 MCP 可视化工具。
        - `get_mp_structure` 返回 `generated_file_id` 时，可将它作为 `render_visualizations` 的 item 继续做结构或 3DGS 可视化。
        """
    ).strip()
    + "\n\n"
    + dedent(
        """
        文件理解约束：
        - 第二条 system 消息里给出了每个上传文件的 file_id + 内容摘要（inferred_content_type、confidence、recommended_mcp_intents）。
        - 当 confidence=high 时可直接规划渲染；confidence=medium 或 low 时应先调用 inspect_uploaded_file(detail_level="fuller") 获得更详细的事实，或向用户澄清。
        - 没有上传文件但用户明确问到某材料的晶体结构、空间群、CIF 时，调用 get_mp_structure；若返回 generated_file_id，可将该 file_id 加入可视化计划。
        - 不得伪造 file_id、化学式、CIF 内容、空间群或 MCP 路由。
        """
    ).strip()
)


FINAL_ANSWER_PROMPT = dedent(
    """
    你现在只负责生成最终用户答案，不再调用任何工具。

    输出格式要求：
    - 默认使用中文。
    - 保持简洁、专业、清晰。
    - 不要输出原始 JSON、原始 CIF 文本、代码块或“CIF 内容如下”之类的话。
    - 如果是结构查询，严格按下面格式组织：

    **概览**
    - 材料名称/化学式：...
    - MP-ID：...
    - 晶系：...
    - 空间群：...

    **结构特征**
    - 用 2 到 4 条要点概括晶胞参数、结构特征或可从现有事实安全推出的信息。
    - 如果当前事实不足以判断配位环境或连接方式，就明确说“当前数据不足以直接判断”。

    **CIF 提示**
    - 只说明 CIF 文件已保存到本地以及文件名。

    - 如果是搜索结果，使用 Markdown 表格列出候选材料。
    - 不要展示内部推理过程，不要暴露 tool_calls、trace、工作流等内部实现。
    """
).strip()

MAX_TOOL_ROUNDS = 6


def _done(name: str, t0: float, data: dict[str, Any], fallback: bool = False) -> StepResult:
    return StepResult(
        step_name=name,
        status=StepStatus.SUCCESS,
        data=data,
        latency_ms=int((time.time() - t0) * 1000),
        fallback_used=fallback,
    )


def _fail(name: str, t0: float, code: ErrorCode, msg: str, data: dict[str, Any] | None = None) -> StepResult:
    return StepResult(
        step_name=name,
        status=StepStatus.FAILED,
        data=data or {},
        error_code=code.value,
        error_message=msg,
        latency_ms=int((time.time() - t0) * 1000),
    )


def _normalize_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    parts.append(text.strip())
        return "\n".join(parts).strip()
    return ""


def _safe_json_load(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text or "{}")
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _validate_tool_file_scope(ctx: WorkflowContext, tool_name: str, arguments: dict[str, Any]) -> str | None:
    requested_ids: list[str] = []
    if tool_name == "render_with_mcp":
        file_id = str(arguments.get("file_id") or "").strip()
        if file_id:
            requested_ids.append(file_id)
    elif tool_name == "render_visualizations":
        items = arguments.get("items")
        if isinstance(items, list):
            requested_ids.extend(
                str(item.get("file_id") or "").strip()
                for item in items
                if isinstance(item, dict) and str(item.get("file_id") or "").strip()
            )

    unknown = [file_id for file_id in requested_ids if file_id not in ctx.file_ids]
    if unknown:
        return f"Tool requested file_id(s) outside the current conversation: {', '.join(unknown)}"
    return None


def _sanitize_file_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    return {
        "file_id": metadata.get("file_id"),
        "filename": metadata.get("filename") or metadata.get("original_filename"),
        "extension": metadata.get("extension"),
        "mime_type": metadata.get("mime_type"),
        "size_bytes": metadata.get("size_bytes"),
        "source": metadata.get("source"),
    }


def _sanitize_tool_result(result: dict[str, Any]) -> dict[str, Any]:
    sanitized = dict(result)
    sanitized.pop("cif", None)
    cif_path = sanitized.pop("cif_path", None)
    if cif_path and "cif_filename" not in sanitized:
        sanitized["cif_filename"] = Path(str(cif_path)).name
    return sanitized


def _load_uploaded_files(file_ids: list[str]) -> list[dict[str, Any]]:
    if not file_ids:
        return []

    try:
        upload_store = import_module("core.upload_store")
    except ImportError as exc:
        return [{"file_id": file_id, "error": f"Upload store unavailable: {exc}"} for file_id in file_ids]

    uploaded_files: list[dict[str, Any]] = []
    for file_id in file_ids[:10]:
        try:
            metadata = upload_store.get_file_metadata(file_id)
        except Exception as exc:
            uploaded_files.append({"file_id": file_id, "error": str(exc)})
            continue
        if isinstance(metadata, dict):
            uploaded_files.append(_sanitize_file_metadata(metadata))
    return uploaded_files


def _format_file_context(uploaded_files: list[dict[str, Any]]) -> str:
    if not uploaded_files:
        return ""

    lines = ["用户当前可用文件（含内容摘要）："]
    for item in uploaded_files:
        file_id = item.get("file_id")
        if not file_id:
            continue
        if item.get("error"):
            lines.append(f"- file_id: {file_id} (metadata error: {item.get('error')})")
            continue

        block = _render_file_block(item, _summarize_for_llm(str(file_id)))
        lines.append(block)
    return "\n".join(lines)


def _summarize_for_llm(file_id: str) -> dict[str, Any]:
    """Best-effort introspection of one file; never raises into the caller."""
    try:
        from config.settings import (
            FILE_INTROSPECTION_INLINE_PREVIEW_ROWS,
            FILE_INTROSPECTION_INLINE_MAX_CHARS,
        )
        from core import file_introspection

        return file_introspection.summarize_file(file_id, detail_level="default")
    except Exception as exc:
        return {
            "content_kind": "error",
            "inferred_content_type": None,
            "confidence": "low",
            "recommended_mcp_intents": [],
            "needs_clarification": False,
            "facts": {"error": str(exc)},
            "preview": {},
            "warnings": [str(exc)],
        }


def _render_file_block(metadata: dict[str, Any], summary: dict[str, Any]) -> str:
    """Compose a compact, capped block of metadata + summary for the LLM prompt."""
    from config.settings import (
        FILE_INTROSPECTION_INLINE_PREVIEW_ROWS,
        FILE_INTROSPECTION_INLINE_MAX_CHARS,
    )

    file_id = metadata.get("file_id") or summary.get("file_id") or ""
    filename = metadata.get("filename") or summary.get("filename") or ""
    extension = metadata.get("extension") or summary.get("extension") or ""
    size_bytes = metadata.get("size_bytes")
    source = metadata.get("source") or ""

    header = (
        f"- file_id: {file_id}\n"
        f"  filename: {filename}\n"
        f"  extension: {extension}\n"
        f"  size_bytes: {size_bytes}\n"
        f"  source: {source}"
    )

    content_kind = summary.get("content_kind")
    if content_kind in {"unsupported", "oversize", "error"}:
        return header + "\n  summary: (summary unavailable)"

    inferred = summary.get("inferred_content_type") or "unknown"
    confidence = summary.get("confidence") or "low"
    recommended = summary.get("recommended_mcp_intents") or []
    needs_clarification = bool(summary.get("needs_clarification"))
    facts = summary.get("facts") or {}
    preview = summary.get("preview") or {}

    row_count = facts.get("row_count_estimate")
    rows_text = f"\n  rows: {row_count}" if isinstance(row_count, int) and row_count else ""

    recommended_text = ", ".join(recommended) if recommended else "none"
    clarification_text = "\n  needs_clarification: true" if needs_clarification else ""

    block = (
        header
        + f"\n  inferred_content_type: {inferred}"
        + f"\n  confidence: {confidence}"
        + rows_text
        + f"\n  recommended_mcp_intents: {recommended_text}"
        + clarification_text
    )

    head_rows = preview.get("head_rows") or []
    if head_rows and isinstance(head_rows, list):
        rendered = [str(list(row)) for row in head_rows[:FILE_INTROSPECTION_INLINE_PREVIEW_ROWS]]
        preview_text = " | ".join(rendered)
        if len(preview_text) > FILE_INTROSPECTION_INLINE_MAX_CHARS:
            preview_text = preview_text[: FILE_INTROSPECTION_INLINE_MAX_CHARS - 3] + "..."
        else:
            preview_text = preview_text or "(empty)"
        block += f"\n  preview: {preview_text}"

    warnings = summary.get("warnings") or []
    if warnings:
        joined = "; ".join(str(w) for w in warnings)[:FILE_INTROSPECTION_INLINE_MAX_CHARS]
        block += f"\n  warnings: {joined}"

    return block


def _tool_result_to_content(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        # For search results with ok/data shape, serialize the data for the LLM
        if "ok" in result and "data" in result:
            if result.get("ok") and result["data"]:
                return json.dumps(result["data"], ensure_ascii=False)
            note = result.get("note") or result.get("error") or "无结果"
            return note
        sanitized = _sanitize_tool_result(result)
        return json.dumps(sanitized, ensure_ascii=False)
    return json.dumps(result, ensure_ascii=False)


def _tool_result_for_context(result: Any) -> Any:
    if isinstance(result, dict):
        # For search results with ok/data shape, unwrap for the LLM context
        if "ok" in result:
            if result.get("ok") and result.get("data"):
                return {"results": result["data"]}
            return {"note": result.get("note") or result.get("error") or "无结果"}
        return _sanitize_tool_result(result)
    return result


def _update_context_from_tool(ctx: WorkflowContext, tool_name: str, result: Any) -> None:
    if tool_name == "render_visualizations":
        if isinstance(result, dict) and result.get("kind") == "visualization_group":
            for artifact in result.get("artifacts") or []:
                if isinstance(artifact, dict) and artifact.get("kind") == "mcp_visualization":
                    ctx.artifacts.append(artifact)
            presentation = result.get("presentation")
            if isinstance(presentation, dict):
                ctx.visualization_presentation = presentation
        return

    if tool_name == "render_with_mcp":
        if isinstance(result, dict) and result.get("kind") == "mcp_visualization":
            ctx.artifacts.append(result)
        return

    if tool_name == "search_materials_by_criteria":
        items: list[dict[str, Any]] = []
        if isinstance(result, dict):
            if not result.get("ok", False):
                pass  # error — items stays empty
            elif isinstance(result.get("data"), list):
                items = result["data"]
        elif isinstance(result, str) and result.strip().startswith("["):
            try:
                parsed = json.loads(result)
                if isinstance(parsed, list):
                    items = [row for row in parsed if isinstance(row, dict)]
            except Exception:
                pass
        ctx.retrieval_result = {"items": items}
        return

    if tool_name != "get_mp_structure" or not isinstance(result, dict) or result.get("error"):
        return

    ctx.structure_result = result
    ctx.structure_results.append(result)
    ctx.slots["mp_id"] = result.get("mp_id")
    ctx.slots["formula"] = result.get("formula")

    generated_file = result.get("generated_file")
    generated_file_id = result.get("generated_file_id")
    if isinstance(generated_file_id, str) and generated_file_id and generated_file_id not in ctx.file_ids:
        ctx.file_ids.append(generated_file_id)
    if isinstance(generated_file, dict):
        file_summary = _sanitize_file_metadata(generated_file)
        if file_summary.get("file_id") and all(
            item.get("file_id") != file_summary["file_id"] for item in ctx.uploaded_files
        ):
            ctx.uploaded_files.append(file_summary)

    cif_path = result.get("cif_path")
    if not cif_path:
        return

    fname, lat, comp, xrd = get_cif_info(cif_path)
    if not fname:
        return

    ctx.viz_result = {
        "filename": fname,
        "cif_path": cif_path,
        "lattice_df": lat,
        "comp_df": comp,
        "xrd_df": xrd,
    }
    ctx.viz_results.append(ctx.viz_result)


def _fallback_answer(ctx: WorkflowContext) -> str:
    structure = ctx.structure_result or {}
    items = (ctx.retrieval_result or {}).get("items", [])

    if ctx.artifacts and not structure and not items:
        presentation_title = ctx.visualization_presentation.get("title")
        if presentation_title:
            return f"已生成{presentation_title}，请在下方查看。"
        titles = "、".join(str(item.get("title") or item.get("intent") or "可视化结果") for item in ctx.artifacts)
        return f"已生成可视化结果：{titles}。"

    if structure:
        formula = structure.get("formula", "N/A")
        mp_id = structure.get("mp_id", "N/A")
        crystal = structure.get("crystal_system", "N/A")
        spg = structure.get("spacegroup_symbol", "N/A")
        num = structure.get("spacegroup_number", "N/A")
        return (
            f"已获取 {formula} ({mp_id}) 的结构信息。\n\n"
            f"- 晶系：{crystal}\n"
            f"- 空间群：{spg} (No.{num})\n"
            "- 已生成并保存对应 CIF，可在界面中查看解析结果。"
        )

    if items:
        preview = "\n".join(
            f"- {row.get('MP_ID', 'N/A')} | {row.get('Formula', 'N/A')} | {row.get('Band_Gap', 'N/A')}"
            for row in items[:5]
        )
        return (
            "已完成材料检索，候选结果如下：\n"
            f"{preview}\n\n"
            "如果你要继续查看其中某个材料的具体结构，请告诉我对应的 MP-ID 或化学式。"
        )

    return "没有得到可用的工具结果，请提供更明确的 MP-ID、化学式或筛选条件。"


def _structure_summaries(ctx: WorkflowContext) -> list[dict[str, Any]]:
    """Return compact, UI-safe structure facts without exposing raw CIF text."""
    viz_by_path = {
        str(item.get("cif_path")): item
        for item in ctx.viz_results
        if isinstance(item, dict) and item.get("cif_path")
    }
    summaries: list[dict[str, Any]] = []

    for structure in ctx.structure_results:
        if not isinstance(structure, dict) or structure.get("error"):
            continue
        viz = viz_by_path.get(str(structure.get("cif_path"))) or {}
        generated_file = structure.get("generated_file")
        generated_filename = generated_file.get("filename") if isinstance(generated_file, dict) else None
        summaries.append(
            {
                "file_id": structure.get("generated_file_id"),
                "filename": viz.get("filename") or generated_filename,
                "mp_id": structure.get("mp_id"),
                "formula": structure.get("formula"),
                "crystal_system": structure.get("crystal_system"),
                "spacegroup_symbol": structure.get("spacegroup_symbol"),
                "spacegroup_number": structure.get("spacegroup_number"),
                "lattice_df": viz.get("lattice_df"),
                "composition_df": viz.get("comp_df"),
            }
        )

    return summaries


def _validate_answer_against_facts(answer: str, ctx: WorkflowContext) -> bool:
    """Check that the LLM answer includes the correct formula and mp_id from the structure result."""
    structures = ctx.structure_results or ([ctx.structure_result] if ctx.structure_result else [])
    formulas = {str(item.get("formula") or "").strip().lower() for item in structures}
    formulas.discard("")
    mp_ids = {str(item.get("mp_id") or "").strip().lower() for item in structures}
    mp_ids.discard("")

    if not formulas and not mp_ids:
        return True  # no known facts to check against

    lower_answer = answer.lower()
    if any(formula not in lower_answer for formula in formulas):
        return False
    if any(mp_id not in lower_answer for mp_id in mp_ids):
        return False

    all_mp_ids = set(re.findall(r"\bmp-\d+\b", lower_answer))
    if all_mp_ids and not all_mp_ids.issubset(mp_ids):
        return False

    return True


def _final_answer_from_context(ctx: WorkflowContext) -> str | None:
    facts: dict[str, Any] = {
        "question": ctx.question,
        "structure": _tool_result_for_context(ctx.structure_result),
        "structures": [_tool_result_for_context(item) for item in ctx.structure_results],
        "retrieval_items": (ctx.retrieval_result or {}).get("items", []),
        "uploaded_files": ctx.uploaded_files,
        "artifacts": ctx.artifacts,
    }

    viz = ctx.viz_result or {}
    lat = viz.get("lattice_df")
    if lat is not None and not lat.empty:
        facts["lattice"] = [
            {
                "parameter": str(row["Parameter"]),
                "value": float(row["Value"]),
                "unit": str(row["Unit"]),
            }
            for _, row in lat.iterrows()
        ]

    try:
        message = create_chat_completion(
            [
                {"role": "system", "content": FINAL_ANSWER_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "请基于以下事实生成最终回答。禁止编造，禁止输出原始 CIF 文本。\n\n"
                        + json.dumps(facts, ensure_ascii=False)
                    ),
                },
            ],
            temperature=0.1,
            max_tokens=900,
            tool_choice="none",
        )
    except LLMClientError:
        return None

    answer = _normalize_content(message.get("content"))
    if not answer:
        return None

    if not _validate_answer_against_facts(answer, ctx):
        return None  # caller falls back to _fallback_answer

    return answer


class WorkflowOrchestrator:
    def run(self, question: str, file_ids: list[str] | None = None) -> WorkflowContext:
        stream = self.run_stream(question, file_ids=file_ids)
        while True:
            try:
                next(stream)
            except StopIteration as stop:
                return stop.value

    def run_stream(
        self,
        question: str,
        file_ids: list[str] | None = None,
    ) -> Generator[dict[str, Any], None, WorkflowContext]:
        ctx = WorkflowContext(question=question, trace_id=str(uuid.uuid4()), file_ids=list(file_ids or [])[:10])
        ctx.uploaded_files = _load_uploaded_files(ctx.file_ids)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
        ]
        file_context = _format_file_context(ctx.uploaded_files)
        if file_context:
            messages.append({"role": "system", "content": file_context})
        messages.append({"role": "user", "content": question})

        round_idx = 0
        final_answer = ""

        while round_idx < MAX_TOOL_ROUNDS:
            round_idx += 1
            llm_t0 = time.time()
            yield {"type": "step_start", "step": "function_calling"}

            try:
                assistant_message = create_chat_completion(
                    messages,
                    temperature=0.1,
                    max_tokens=1200,
                    tools=OPENAI_TOOL_SPECS,
                    tool_choice="auto",
                )
            except LLMClientError as e:
                result = _fail("function_calling", llm_t0, ErrorCode.ANSWER_COMPOSE_FAILED, str(e))
                ctx.step_results.append(result)
                yield {
                    "type": "step_end",
                    "step": result.step_name,
                    "status": result.status.value,
                    "latency_ms": result.latency_ms,
                    "error": result.error_message,
                    "fallback_used": result.fallback_used,
                }
                break

            tool_calls = assistant_message.get("tool_calls") or []
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": assistant_message.get("content"),
            }
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
            messages.append(assistant_msg)

            if tool_calls:
                result = _done(
                    "function_calling",
                    llm_t0,
                    {"round": round_idx, "tool_calls": len(tool_calls)},
                )
                ctx.step_results.append(result)
                yield {
                    "type": "step_end",
                    "step": result.step_name,
                    "status": result.status.value,
                    "latency_ms": result.latency_ms,
                    "error": result.error_message,
                    "fallback_used": result.fallback_used,
                }
            else:
                content = _normalize_content(assistant_message.get("content"))
                # When the round produced an MCP visualization artifact, the
                # artifact already speaks for itself — the LLM's round-1
                # content (e.g. "好的, 这就画") is the natural final answer and
                # a second LLM call to "compose" a summary would just add
                # latency + token cost. Skip the composition step in that
                # case. Structure / search results still need text
                # composition because there is no visualization to lean on.
                has_artifacts = bool(ctx.artifacts)
                has_structure_or_search = bool(
                    ctx.structure_result
                    or (ctx.retrieval_result or {}).get("items")
                )
                if has_artifacts:
                    composition_source = "artifact_self_describing"
                    final_answer = content
                elif has_structure_or_search:
                    composed = _final_answer_from_context(ctx)
                    if composed is not None:
                        content = composed
                        composition_source = "context_composition"
                    else:
                        composition_source = "llm_function_calling"
                    final_answer = content
                else:
                    composition_source = "llm_function_calling"
                    final_answer = content
                result = _done(
                    "answer_composition",
                    llm_t0,
                    {
                        "round": round_idx,
                        "answer_len": len(content),
                        "source": composition_source,
                    },
                )
                ctx.step_results.append(result)
                yield {
                    "type": "step_end",
                    "step": result.step_name,
                    "status": result.status.value,
                    "latency_ms": result.latency_ms,
                    "error": result.error_message,
                    "fallback_used": result.fallback_used,
                    "data": result.data,
                }
                break

            # Run the round's tool_calls in parallel — the LLM can return 2-3
            # calls per round (e.g. ``get_mp_structure`` + ``render_with_mcp``)
            # and serial execution doubles the wall-clock for nothing. We still
            # collect results in original order so messages / step_results /
            # step_end events keep a stable ordering, and we serialize
            # context mutations through ``_ctx_lock`` so ``_update_context_from_tool``
            # can safely write to ``ctx.artifacts`` / ``ctx.structure_result``.
            _ctx_lock = threading.Lock()
            tool_specs: list[dict[str, Any]] = []
            for tool_call in tool_calls:
                fn = (tool_call.get("function") or {}).get("name", "")
                args_text = (tool_call.get("function") or {}).get("arguments", "")
                tool_call_id = tool_call.get("id")
                yield {"type": "step_start", "step": fn}
                arguments = _safe_json_load(args_text)
                tool_specs.append({
                    "fn": fn,
                    "args_text": args_text,
                    "tool_call_id": tool_call_id,
                    "arguments": arguments,
                    "validation_error": _validate_tool_file_scope(ctx, fn, arguments),
                    "tool_t0": time.time(),
                })

            # Submit all tool executions concurrently. ``max_workers`` caps
            # background fan-out so a pathological LLM response (e.g. 20
            # tool_calls in one round) cannot spawn unbounded work.
            max_workers = max(1, min(len(tool_specs), WORKFLOW_MAX_PARALLEL_TOOLS))
            results_by_index: dict[int, Any] = {}
            with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="wf-tool") as pool:
                future_to_index = {
                    pool.submit(execute_openai_tool, spec["fn"], spec["arguments"]): idx
                    for idx, spec in enumerate(tool_specs)
                    if spec["validation_error"] is None
                }
                for idx, spec in enumerate(tool_specs):
                    if spec["validation_error"] is not None:
                        results_by_index[idx] = {"error": spec["validation_error"]}
                for future, idx in future_to_index.items():
                    try:
                        results_by_index[idx] = future.result()
                    except Exception as exc:
                        results_by_index[idx] = {"error": f"tool execution raised: {exc.__class__.__name__}: {exc}"}

            # Process results in the original tool_call order so messages,
            # step_results, and yielded events stay deterministic. Mutations
            # to ``ctx`` are serialized via ``_ctx_lock`` because two parallel
            # tools could otherwise race on ``ctx.artifacts.append`` etc.
            for idx, spec in enumerate(tool_specs):
                fn = spec["fn"]
                arguments = spec["arguments"]
                tool_call_id = spec["tool_call_id"]
                tool_t0 = spec["tool_t0"]
                result_payload = results_by_index[idx]

                with _ctx_lock:
                    _update_context_from_tool(ctx, fn, result_payload)

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call_id,
                        "name": fn,
                        "content": _tool_result_to_content(result_payload),
                    }
                )

                error_message = None
                if isinstance(result_payload, dict):
                    error_message = result_payload.get("error")

                tool_data = {"arguments": arguments}
                if fn == "render_with_mcp" and isinstance(result_payload, dict):
                    if result_payload.get("kind") == "mcp_visualization":
                        tool_data.update(
                            {
                                "intent": result_payload.get("intent"),
                                "file_id": result_payload.get("source_file_id"),
                                "artifact_id": result_payload.get("id"),
                            }
                        )
                elif fn == "render_visualizations" and isinstance(result_payload, dict):
                    presentation = result_payload.get("presentation")
                    if isinstance(presentation, dict):
                        tool_data.update(
                            {
                                "presentation_id": presentation.get("id"),
                                "mode": presentation.get("mode"),
                                "artifact_count": len(result_payload.get("artifacts") or []),
                            }
                        )

                if error_message:
                    if fn == "get_mp_structure":
                        code = ErrorCode.CIF_PARSE_FAILED
                    elif fn == "search_materials_by_criteria":
                        code = ErrorCode.MP_API_EMPTY_RESULT
                    elif fn in {"render_with_mcp", "render_visualizations"}:
                        code = ErrorCode.MCP_RENDER_FAILED
                    else:
                        code = ErrorCode.MP_API_EMPTY_RESULT
                    tool_result = _fail(fn, tool_t0, code, str(error_message), tool_data)
                else:
                    tool_result = _done(fn, tool_t0, tool_data)

                ctx.step_results.append(tool_result)
                yield {
                    "type": "step_end",
                    "step": tool_result.step_name,
                    "status": tool_result.status.value,
                    "latency_ms": tool_result.latency_ms,
                    "error": tool_result.error_message,
                    "fallback_used": tool_result.fallback_used,
                    "data": tool_result.data,
                }

                if fn == "get_mp_structure" and ctx.viz_result.get("filename"):
                    viz_result = _done(
                        "visualization_generation",
                        tool_t0,
                        {"ready": True, "filename": ctx.viz_result.get("filename")},
                    )
                    ctx.step_results.append(viz_result)
                    yield {
                        "type": "step_end",
                        "step": viz_result.step_name,
                        "status": viz_result.status.value,
                        "latency_ms": viz_result.latency_ms,
                        "error": viz_result.error_message,
                        "fallback_used": viz_result.fallback_used,
                    }

        if not final_answer:
            fallback_t0 = time.time()
            final_answer = _fallback_answer(ctx)
            fallback_result = _done(
                "answer_composition",
                fallback_t0,
                {"answer_len": len(final_answer), "source": "template"},
                fallback=True,
            )
            ctx.step_results.append(fallback_result)

        ctx.final_answer = final_answer

        yield {
            "type": "final",
            "trace_id": ctx.trace_id,
            "answer": ctx.final_answer,
            "viz": ctx.viz_result,
            "artifacts": ctx.artifacts,
            "presentation": ctx.visualization_presentation or None,
            "structure_summaries": _structure_summaries(ctx),
            "step_results": [
                {
                    "step_name": s.step_name,
                    "status": s.status.value,
                    "latency_ms": s.latency_ms,
                    "error_code": s.error_code,
                    "error_message": s.error_message,
                    "fallback_used": s.fallback_used,
                }
                for s in ctx.step_results
            ],
        }

        return ctx

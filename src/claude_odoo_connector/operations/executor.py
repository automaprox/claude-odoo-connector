"""Ejecución de operaciones de escritura sobre Odoo (compartido por MCP y por el panel de aprobaciones)."""

from __future__ import annotations

from typing import Any

from ..odoo.client import OdooClient
from ..security.policy import OperationKind


async def execute_operation(
    client: OdooClient, kind: str, model: str, payload: dict[str, Any]
) -> dict[str, Any]:
    kind = OperationKind(kind)
    if kind == OperationKind.CREATE:
        ids = await client.create(model, payload["values"])
        return {"created_ids": ids}
    if kind == OperationKind.WRITE:
        await client.write(model, payload["ids"], payload["values"])
        return {"updated_ids": payload["ids"]}
    if kind == OperationKind.UNLINK:
        await client.unlink(model, payload["ids"])
        return {"deleted_ids": payload["ids"]}
    if kind == OperationKind.METHOD:
        result = await client.call(model, payload["method"], payload["ids"], **(payload.get("kwargs") or {}))
        return {"method": payload["method"], "ids": payload["ids"], "result": _summarize_result(result)}
    if kind == OperationKind.MESSAGE:
        msg = await client.message_post(
            model, payload["res_id"], payload["body"], internal_note=payload["internal"]
        )
        return {
            "message_id": msg if isinstance(msg, int) else (msg[0] if isinstance(msg, list) and msg else None)
        }
    if kind == OperationKind.ACTIVITY:
        await client.activity_schedule(
            model,
            payload["ids"],
            activity_type_xmlid=payload.get("activity_type_xmlid") or "mail.mail_activity_data_todo",
            summary=payload.get("summary") or "",
            note=payload.get("note") or "",
            date_deadline=payload.get("date_deadline"),
            user_id=payload.get("user_id"),
        )
        return {"scheduled_on": payload["ids"]}
    raise ValueError(f"Tipo de operación no soportado: {kind}")


def _summarize_result(result: Any) -> Any:
    """Las acciones de Odoo pueden devolver diccionarios de acción de cliente muy grandes."""
    if isinstance(result, dict):
        if "type" in result and str(result.get("type", "")).startswith("ir.actions"):
            return {
                "action": result.get("type"),
                "name": result.get("name"),
                "res_model": result.get("res_model"),
            }
        return {k: result[k] for k in list(result)[:20]}
    if isinstance(result, list) and len(result) > 50:
        return result[:50] + ["…"]
    return result

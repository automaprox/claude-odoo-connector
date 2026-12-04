"""Mapa de conceptos de negocio → modelos técnicos de Odoo.

Permite que Claude traduzca peticiones en lenguaje natural ("clientes de Almería con oportunidades
abiertas") a modelos y campos sin que el usuario conozca la estructura interna. El mapa se
contrasta en tiempo real con la instancia: sólo se devuelven los modelos instalados y accesibles.
"""

from __future__ import annotations

from typing import Any

BUSINESS_CONCEPTS: list[dict[str, Any]] = [
    {
        "concept": "Clientes, proveedores y contactos",
        "model": "res.partner",
        "key_fields": ["name", "is_company", "email", "phone", "city", "state_id", "country_id", "vat",
                       "customer_rank", "supplier_rank", "user_id", "category_id", "parent_id"],
        "hints": "Clientes: customer_rank > 0. Proveedores: supplier_rank > 0. Empresas: is_company = true. "
                 "Provincia: state_id (p. ej. [['state_id.name','ilike','Almería']]); ciudad: city.",
    },
    {
        "concept": "Oportunidades y leads (CRM)",
        "model": "crm.lead",
        "key_fields": ["name", "type", "partner_id", "stage_id", "user_id", "team_id", "expected_revenue",
                       "probability", "date_deadline", "priority", "active", "won_status", "lost_reason_id"],
        "hints": "type = 'opportunity' u 'lead'. Abiertas: active = true y stage_id.is_won = false. "
                 "Perdidas: active = false con probability = 0 (usar context active_test=false o "
                 "['active','in',[true,false]]). Etapas en crm.stage.",
    },
    {
        "concept": "Presupuestos y pedidos de venta",
        "model": "sale.order",
        "key_fields": ["name", "partner_id", "state", "date_order", "amount_untaxed", "amount_total",
                       "user_id", "validity_date", "invoice_status", "opportunity_id"],
        "hints": "Presupuesto: state in ['draft','sent']. Pedido confirmado: state = 'sale'. "
                 "Cancelado: 'cancel'. Hasta Odoo 16 existe además 'done' (bloqueado); desde 17 se usa locked.",
    },
    {
        "concept": "Facturas, abonos y asientos",
        "model": "account.move",
        "key_fields": ["name", "move_type", "partner_id", "invoice_date", "invoice_date_due", "state",
                       "payment_state", "amount_untaxed", "amount_total", "amount_residual", "currency_id"],
        "hints": "Facturas de cliente: move_type = 'out_invoice'; abonos: 'out_refund'; proveedor: 'in_invoice'. "
                 "Publicadas: state = 'posted'. Pendientes de cobro: payment_state in ['not_paid','partial']. "
                 "Vencidas: invoice_date_due < hoy y amount_residual > 0.",
    },
    {
        "concept": "Pagos",
        "model": "account.payment",
        "key_fields": ["name", "partner_id", "amount", "date", "payment_type", "state", "journal_id"],
        "hints": "payment_type = 'inbound' (cobros) u 'outbound' (pagos).",
    },
    {
        "concept": "Productos y servicios",
        "model": "product.template",
        "key_fields": ["name", "default_code", "type", "list_price", "standard_price", "categ_id",
                       "sale_ok", "purchase_ok", "active"],
        "hints": "Variantes en product.product. Servicios: type = 'service'.",
    },
    {
        "concept": "Proyectos",
        "model": "project.project",
        "key_fields": ["name", "partner_id", "user_id", "date_start", "date", "stage_id", "active"],
        "hints": "",
    },
    {
        "concept": "Tareas",
        "model": "project.task",
        "key_fields": ["name", "project_id", "stage_id", "user_ids", "date_deadline", "priority", "state"],
        "hints": "Asignados en user_ids (many2many). En Odoo 17+ state indica el estado (p. ej. '1_done').",
    },
    {
        "concept": "Empleados",
        "model": "hr.employee",
        "key_fields": ["name", "job_title", "department_id", "parent_id", "work_email", "work_phone", "active"],
        "hints": "",
    },
    {
        "concept": "Usuarios de Odoo",
        "model": "res.users",
        "key_fields": ["name", "login", "email", "active", "company_id"],
        "hints": "Sólo lectura recomendada.",
    },
    {
        "concept": "Actividades planificadas",
        "model": "mail.activity",
        "key_fields": ["res_model", "res_id", "res_name", "activity_type_id", "summary", "date_deadline",
                       "user_id", "state"],
        "hints": "Para crear actividades usa la herramienta schedule_activity.",
    },
    {
        "concept": "Mensajes y notas del historial (chatter)",
        "model": "mail.message",
        "key_fields": ["model", "res_id", "body", "author_id", "date", "message_type", "subtype_id"],
        "hints": "Para añadir notas usa la herramienta post_message.",
    },
    {
        "concept": "Compras",
        "model": "purchase.order",
        "key_fields": ["name", "partner_id", "state", "date_order", "amount_total", "user_id"],
        "hints": "Petición de presupuesto: state in ['draft','sent']; pedido: 'purchase'.",
    },
    {
        "concept": "Inventario: albaranes y existencias",
        "model": "stock.picking",
        "key_fields": ["name", "partner_id", "picking_type_id", "state", "scheduled_date", "origin"],
        "hints": "Existencias en stock.quant (product_id, location_id, quantity).",
    },
    {
        "concept": "Calendario y reuniones",
        "model": "calendar.event",
        "key_fields": ["name", "start", "stop", "partner_ids", "user_id", "location"],
        "hints": "",
    },
    {
        "concept": "Equipos comerciales",
        "model": "crm.team",
        "key_fields": ["name", "user_id", "member_ids"],
        "hints": "",
    },
    {
        "concept": "Empresas del grupo",
        "model": "res.company",
        "key_fields": ["name", "vat", "currency_id", "city", "country_id"],
        "hints": "",
    },
]  # fmt: skip

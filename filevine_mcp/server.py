#!/usr/bin/env python3
"""Filevine MCP server — MCP tools for the Filevine API."""

import asyncio
import json
import logging
import os
from functools import wraps
from importlib.metadata import PackageNotFoundError, version
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field, ValidationError
from starlette.applications import Starlette

import filevine_mcp
from filevine_mcp.client import FileVineClient, FilevineClientError
from filevine_mcp.url_security import UnsafeURL, validate_public_https

logger = logging.getLogger(__name__)

ListLimit = Annotated[
    int,
    Field(
        ge=1,
        le=200,
        description="Maximum number of records returned across the API response.",
    ),
]
ListOffset = Annotated[
    int,
    Field(ge=0, description="Zero-based record offset for Filevine pagination."),
]
LegacyPage = Annotated[int, Field(ge=1)]
ProjectSortBy = Literal[
    "projectOrClientName",
    "projectName",
    "clientName",
    "phaseName",
    "phaseDate",
    "phaseId",
    "lastActivity",
    "createdDate",
    "projectId",
    "projectTypeId",
    "clientId",
    "firstPrimaryName",
    "firstPrimaryUsername",
]
SortOrder = Literal["asc", "desc"]


class SafeMCPServer(MCPServer):
    """Sanitize errors raised before the registered function is called."""

    async def call_tool(self, name, arguments, context=None):
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as exc:
            cause = exc.__cause__
            tool = self._tool_manager.get_tool(name)
            if isinstance(cause, ValidationError):
                properties = tool.parameters.get("properties", {}) if tool else {}
                for error in cause.errors(include_input=False, include_url=False):
                    location = error.get("loc", ())
                    field = location[0] if location else None
                    if field in properties:
                        spec = properties[field]
                        expected = spec.get("type", "the documented shape")
                        if "minimum" in spec:
                            expected += f" greater than or equal to {spec['minimum']}"
                        if "maximum" in spec:
                            expected += f" and less than or equal to {spec['maximum']}"
                        raise ToolError(
                            f"Invalid argument '{field}'; expected {expected}."
                        ) from None
                raise ToolError(
                    "Invalid arguments; use the documented input schema."
                ) from None
            if isinstance(cause, FilevineClientError):
                raise ToolError(str(exc)) from None
            raise ToolError(
                "Filevine request failed unexpectedly. Check configuration and try again."
            ) from None


def _package_version() -> str:
    """Distribution version; falls back when imported from a bare checkout."""
    try:
        return version("filevine-mcp")
    except PackageNotFoundError:
        return getattr(filevine_mcp, "__version__", "0.0.0+local")


mcp = SafeMCPServer(
    "filevine",
    title="Filevine MCP",
    version=_package_version(),
    instructions=(
        "Filevine legal practice management. "
        "Manage projects (matters), contacts, tasks, notes, documents, billing, and more. "
        "Projects are the core entity — most resources belong to a project."
    ),
)

_raw_tool = mcp.tool


def _safe_tool(*args, **kwargs):
    def decorator(fn):
        @wraps(fn)
        def wrapped(*fn_args, **fn_kwargs):
            try:
                return fn(*fn_args, **fn_kwargs)
            except FilevineClientError:
                raise
            except UnsafeURL:
                raise FilevineClientError(
                    "Destination must be a public HTTPS URL approved by "
                    "FILEVINE_ALLOWED_DESTINATION_HOSTS; configure trusted hostnames."
                ) from None
            except ValueError as e:
                message = str(e)
                if message == "FILEVINE_ORG_ID is required. Run filevine-mcp-setup.":
                    safe_message = message
                else:
                    safe_message = "Invalid tool arguments. Check the supplied values."
                logger.warning(
                    "Filevine tool call rejected",
                    extra={
                        "event": "tool_call_rejected",
                        "tool": fn.__name__,
                        "reason": "invalid_arguments",
                    },
                )
                raise FilevineClientError(safe_message) from None
            except Exception:
                logger.warning(
                    "Filevine tool call failed",
                    extra={"event": "tool_call_failed", "tool": fn.__name__},
                )
                raise FilevineClientError(
                    "Filevine request failed unexpectedly. Check configuration and try again."
                ) from None

        return _raw_tool(*args, **kwargs)(wrapped)

    return decorator


mcp.tool = _safe_tool

_raw_resource = mcp.resource


def _safe_resource(*args, **kwargs):
    def decorator(fn):
        @wraps(fn)
        def wrapped(*fn_args, **fn_kwargs):
            try:
                return fn(*fn_args, **fn_kwargs)
            except FilevineClientError as e:
                raise ResourceError(str(e)) from None
            except Exception:
                logger.warning(
                    "Filevine resource read failed",
                    extra={"event": "resource_read_failed", "resource": fn.__name__},
                )
                raise ResourceError(
                    "Filevine resource could not be read. Check configuration and try again."
                ) from None

        return _raw_resource(*args, **kwargs)(wrapped)

    return decorator


mcp.resource = _safe_resource


def _c():
    return FileVineClient()


def _confirmation_required(tool: str, message: str) -> str:
    """Raise a safe MCP tool error and emit a PII-free rejection event."""
    logger.warning(
        "Filevine tool call rejected",
        extra={
            "event": "tool_call_rejected",
            "tool": tool,
            "reason": "confirmation_required",
        },
    )
    raise FilevineClientError(message)


def _legacy_pagination(
    limit: int,
    offset: int,
    page: int | None,
    page_size: int | None,
) -> tuple[int, int]:
    """Translate retained page/page_size arguments to Filevine limit/offset."""
    effective_limit = page_size if page_size is not None else limit
    effective_offset = (page - 1) * effective_limit if page is not None else offset
    return effective_limit, effective_offset


def _fields(fields_json: str) -> dict:
    if not fields_json:
        return {}
    try:
        fields = json.loads(fields_json)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid fields_json: {e}") from e
    if not isinstance(fields, dict):
        raise ValueError("fields_json must be a JSON object")
    return fields


# ── Users ──────────────────────────────────────────────────────────────────────


@mcp.tool()
def get_current_user() -> str:
    """Get the currently authenticated user (me)."""
    return json.dumps(_c().get_me(), indent=2)


@mcp.tool()
def list_users(limit: ListLimit = 50, offset: ListOffset = 0) -> str:
    """List all users in the organisation."""
    return json.dumps(_c().list_users(limit=limit, offset=offset), indent=2)


@mcp.tool()
def get_user(user_id: str) -> str:
    """Get a user by ID."""
    return json.dumps(_c().get_user(user_id), indent=2)


@mcp.tool()
def get_user_tasks(
    user_id: str,
    limit: ListLimit = 50,
    offset: ListOffset = 0,
    page: LegacyPage | None = None,
    page_size: ListLimit | None = None,
) -> str:
    """Get tasks assigned to a user."""
    limit, offset = _legacy_pagination(limit, offset, page, page_size)
    return json.dumps(
        _c().get_user_tasks(user_id, limit=limit, offset=offset), indent=2
    )


@mcp.tool()
def get_user_appointments(
    user_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """Get appointments for a user."""
    return json.dumps(
        _c().get_user_appointments(user_id, limit=limit, offset=offset), indent=2
    )


@mcp.tool()
def get_user_recent_projects(user_id: str) -> str:
    """Get recently accessed projects for a user."""
    return json.dumps(_c().get_user_recent_projects(user_id), indent=2)


@mcp.tool()
def get_user_project_access(
    user_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """Get the list of projects a user has access to."""
    return json.dumps(
        _c().get_user_project_access(user_id, limit=limit, offset=offset), indent=2
    )


# ── Projects (Matters) ─────────────────────────────────────────────────────────


@mcp.tool()
def list_projects(
    limit: ListLimit = 50,
    offset: ListOffset = 0,
    sort_by: ProjectSortBy = "projectId",
    order_by: SortOrder = "desc",
    page: LegacyPage | None = None,
    page_size: ListLimit | None = None,
) -> str:
    """List projects with a true total cap and caller-controlled ordering."""
    limit, offset = _legacy_pagination(limit, offset, page, page_size)
    return json.dumps(
        _c().list_projects(
            limit=limit,
            offset=offset,
            sort_by=sort_by,
            order_by=order_by,
        ),
        indent=2,
    )


@mcp.tool()
def get_project(project_id: str) -> str:
    """Get a project by ID."""
    return json.dumps(_c().get_project(project_id), indent=2)


@mcp.tool()
def create_project(
    project_type_id: str = "",
    name: str = "",
    description: str = "",
    fields_json: str = "",
) -> str:
    """Create a new project. Use fields_json for additional fields as a JSON object."""
    data = _fields(fields_json)
    if project_type_id:
        data["projectTypeId"] = project_type_id
    if name:
        data["name"] = name
    if description:
        data["description"] = description
    return json.dumps(_c().create_project(**data), indent=2)


@mcp.tool()
def update_project(
    project_id: str,
    name: str = "",
    description: str = "",
    status: str = "",
    fields_json: str = "",
) -> str:
    """Update a project. Use fields_json for additional fields as a JSON object."""
    data = _fields(fields_json)
    if name:
        data["name"] = name
    if description:
        data["description"] = description
    if status:
        data["status"] = status
    return json.dumps(_c().update_project(project_id, **data), indent=2)


@mcp.tool()
def archive_project(project_id: str, confirm: bool = False) -> str:
    """Archive (soft-delete) a project.

    DESTRUCTIVE. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "archive_project",
            "archive_project requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(_c().archive_project(project_id), indent=2)


@mcp.tool()
def get_project_vitals(project_id: str) -> str:
    """Get the vitals (key fields) for a project."""
    return json.dumps(_c().get_project_vitals(project_id), indent=2)


@mcp.tool()
def get_project_form(project_id: str, selector: str) -> str:
    """Get a custom form section on a project by selector name."""
    return json.dumps(_c().get_project_form(project_id, selector), indent=2)


@mcp.tool()
def update_project_form(project_id: str, selector: str, fields_json: str) -> str:
    """Update a custom form section on a project. fields_json is a JSON object of field values."""
    data = _fields(fields_json)
    return json.dumps(_c().update_project_form(project_id, selector, **data), indent=2)


# ── Project Contacts ───────────────────────────────────────────────────────────


@mcp.tool()
def get_project_contacts(
    project_id: str,
    limit: ListLimit = 50,
    offset: ListOffset = 0,
    sort_by: str = "",
    order_by: SortOrder = "desc",
) -> str:
    """Get all contacts associated with a project."""
    return json.dumps(
        _c().get_project_contacts(
            project_id,
            limit=limit,
            offset=offset,
            sort_by=sort_by,
            order_by=order_by,
        ),
        indent=2,
    )


@mcp.tool()
def add_contact_to_project(
    project_id: str,
    contact_id: str,
    role: str = "",
    fields_json: str = "",
) -> str:
    """Add a contact to a project with an optional role."""
    data = _fields(fields_json)
    if role:
        data["role"] = role
    return json.dumps(
        _c().add_contact_to_project(project_id, contact_id, **data), indent=2
    )


@mcp.tool()
def update_project_contact(
    project_id: str,
    project_contact_id: str,
    role: str = "",
    fields_json: str = "",
) -> str:
    """Update a contact's role or attributes on a project."""
    data = _fields(fields_json)
    if role:
        data["role"] = role
    return json.dumps(
        _c().update_project_contact(project_id, project_contact_id, **data), indent=2
    )


@mcp.tool()
def remove_contact_from_project(
    project_id: str, project_contact_id: str, confirm: bool = False
) -> str:
    """Remove a contact from a project.

    DESTRUCTIVE. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "remove_contact_from_project",
            "remove_contact_from_project requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(
        _c().remove_contact_from_project(project_id, project_contact_id), indent=2
    )


# ── Project Collections (Custom Sections) ─────────────────────────────────────


@mcp.tool()
def list_collection_items(
    project_id: str,
    selector: str,
    limit: ListLimit = 50,
    offset: ListOffset = 0,
    page: LegacyPage | None = None,
    page_size: ListLimit | None = None,
) -> str:
    """List items in a custom collection section of a project."""
    limit, offset = _legacy_pagination(limit, offset, page, page_size)
    return json.dumps(
        _c().list_collection_items(project_id, selector, limit=limit, offset=offset),
        indent=2,
    )


@mcp.tool()
def get_collection_item(project_id: str, selector: str, unique_id: str) -> str:
    """Get a single item from a custom collection section."""
    return json.dumps(
        _c().get_collection_item(project_id, selector, unique_id), indent=2
    )


@mcp.tool()
def create_collection_item(project_id: str, selector: str, fields_json: str) -> str:
    """Create an item in a custom collection section. fields_json is a JSON object."""
    data = _fields(fields_json)
    return json.dumps(
        _c().create_collection_item(project_id, selector, **data), indent=2
    )


@mcp.tool()
def update_collection_item(
    project_id: str,
    selector: str,
    unique_id: str,
    fields_json: str,
) -> str:
    """Update an item in a custom collection section. fields_json is a JSON object."""
    data = _fields(fields_json)
    return json.dumps(
        _c().update_collection_item(project_id, selector, unique_id, **data), indent=2
    )


@mcp.tool()
def delete_collection_item(
    project_id: str, selector: str, unique_id: str, confirm: bool = False
) -> str:
    """Delete an item from a custom collection section.

    DESTRUCTIVE. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "delete_collection_item",
            "delete_collection_item requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(
        _c().delete_collection_item(project_id, selector, unique_id), indent=2
    )


# ── Project Teams ──────────────────────────────────────────────────────────────


@mcp.tool()
def get_project_team(
    project_id: str,
    limit: ListLimit = 50,
    offset: ListOffset = 0,
    sort_by: str = "",
    order_by: SortOrder = "desc",
) -> str:
    """Get the team members assigned to a project."""
    return json.dumps(
        _c().get_project_team(
            project_id,
            limit=limit,
            offset=offset,
            sort_by=sort_by,
            order_by=order_by,
        ),
        indent=2,
    )


@mcp.tool()
def get_project_team_member(project_id: str, user_id: str) -> str:
    """Get a specific team member on a project."""
    return json.dumps(_c().get_project_team_member(project_id, user_id), indent=2)


@mcp.tool()
def add_team_member_to_project(project_id: str, fields_json: str) -> str:
    """Add a team member to a project. fields_json is a JSON object with userId, role, etc."""
    data = _fields(fields_json)
    return json.dumps(_c().add_team_member(project_id, **data), indent=2)


@mcp.tool()
def update_project_team_member(
    project_id: str,
    user_id: str,
    fields_json: str = "",
) -> str:
    """Update a team member's role on a project."""
    data = _fields(fields_json)
    return json.dumps(
        _c().update_project_team_member(project_id, user_id, **data), indent=2
    )


@mcp.tool()
def remove_project_team_member(
    project_id: str, user_id: str, confirm: bool = False
) -> str:
    """Remove a team member from a project.

    DESTRUCTIVE. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "remove_project_team_member",
            "remove_project_team_member requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(_c().remove_project_team_member(project_id, user_id), indent=2)


# ── Project Appointments ───────────────────────────────────────────────────────


@mcp.tool()
def list_project_appointments(
    project_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """List all appointments for a project."""
    return json.dumps(
        _c().list_project_appointments(project_id, limit=limit, offset=offset),
        indent=2,
    )


@mcp.tool()
def create_project_appointment(
    project_id: str,
    title: str = "",
    start_date: str = "",
    end_date: str = "",
    fields_json: str = "",
) -> str:
    """Create an appointment on a project."""
    data = _fields(fields_json)
    if title:
        data["title"] = title
    if start_date:
        data["startDate"] = start_date
    if end_date:
        data["endDate"] = end_date
    return json.dumps(_c().create_project_appointment(project_id, **data), indent=2)


# ── Project Notes ──────────────────────────────────────────────────────────────


@mcp.tool()
def list_project_notes(
    project_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """List all notes on a project."""
    return json.dumps(
        _c().list_project_notes(project_id, limit=limit, offset=offset), indent=2
    )


@mcp.tool()
def pin_note_to_project(project_id: str, note_id: str) -> str:
    """Pin a note to a project."""
    return json.dumps(_c().pin_note_to_project(project_id, note_id), indent=2)


@mcp.tool()
def unpin_note_from_project(project_id: str, note_id: str) -> str:
    """Unpin a note from a project."""
    return json.dumps(_c().unpin_note_from_project(project_id, note_id), indent=2)


# ── Project Deadlines ──────────────────────────────────────────────────────────


@mcp.tool()
def list_project_deadlines(
    project_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """List all deadlines for a project."""
    return json.dumps(
        _c().list_project_deadlines(project_id, limit=limit, offset=offset),
        indent=2,
    )


@mcp.tool()
def get_project_deadline(project_id: str, deadline_id: str) -> str:
    """Get a specific deadline on a project."""
    return json.dumps(_c().get_project_deadline(project_id, deadline_id), indent=2)


@mcp.tool()
def create_project_deadline(
    project_id: str,
    name: str = "",
    due_date: str = "",
    fields_json: str = "",
) -> str:
    """Create a deadline on a project."""
    data = _fields(fields_json)
    if name:
        data["name"] = name
    if due_date:
        data["dueDate"] = due_date
    return json.dumps(_c().create_project_deadline(project_id, **data), indent=2)


@mcp.tool()
def update_project_deadline(
    project_id: str,
    deadline_id: str,
    name: str = "",
    due_date: str = "",
    fields_json: str = "",
) -> str:
    """Update a deadline on a project."""
    data = _fields(fields_json)
    if name:
        data["name"] = name
    if due_date:
        data["dueDate"] = due_date
    return json.dumps(
        _c().update_project_deadline(project_id, deadline_id, **data), indent=2
    )


@mcp.tool()
def delete_project_deadline(project_id: str, deadline_id: str) -> str:
    """Delete a deadline from a project."""
    return json.dumps(_c().delete_project_deadline(project_id, deadline_id), indent=2)


# ── Project Emails ─────────────────────────────────────────────────────────────


@mcp.tool()
def list_project_emails(
    project_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """List emails associated with a project."""
    return json.dumps(
        _c().list_project_emails(project_id, limit=limit, offset=offset), indent=2
    )


@mcp.tool()
def add_email_to_project(
    project_id: str,
    subject: str = "",
    body: str = "",
    fields_json: str = "",
) -> str:
    """Add an email record to a project."""
    data = _fields(fields_json)
    if subject:
        data["subject"] = subject
    if body:
        data["body"] = body
    return json.dumps(_c().add_email_to_project(project_id, **data), indent=2)


# ── Project Invoices ───────────────────────────────────────────────────────────


@mcp.tool()
def get_project_invoices(
    project_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """Get all invoices for a project."""
    return json.dumps(
        _c().get_project_invoices(project_id, limit=limit, offset=offset), indent=2
    )


@mcp.tool()
def create_invoice(project_id: str, fields_json: str = "") -> str:
    """Create an invoice for a project. fields_json is a JSON object."""
    data = _fields(fields_json)
    return json.dumps(_c().create_invoice(project_id, **data), indent=2)


@mcp.tool()
def update_invoice(project_id: str, invoice_id: str, fields_json: str = "") -> str:
    """Update an invoice on a project."""
    data = _fields(fields_json)
    return json.dumps(_c().update_invoice(project_id, invoice_id, **data), indent=2)


@mcp.tool()
def delete_invoice(project_id: str, invoice_id: str, confirm: bool = False) -> str:
    """Delete an invoice from a project.

    DESTRUCTIVE. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "delete_invoice",
            "delete_invoice requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(_c().delete_invoice(project_id, invoice_id), indent=2)


@mcp.tool()
def finalize_invoice(project_id: str, invoice_id: str, confirm: bool = False) -> str:
    """Finalize an invoice on a project.

    FINANCIAL WRITE. Finalizing an invoice is not easily reversible. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "finalize_invoice",
            "finalize_invoice requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(_c().finalize_invoice(project_id, invoice_id), indent=2)


@mcp.tool()
def get_invoice_pdf(invoice_id: str) -> str:
    """Get the PDF download URL for an invoice."""
    return json.dumps(_c().get_invoice_pdf(invoice_id), indent=2)


@mcp.tool()
def approve_invoice(invoice_id: str, confirm: bool = False) -> str:
    """Approve an invoice.

    FINANCIAL WRITE. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "approve_invoice",
            "approve_invoice requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(_c().approve_invoice(invoice_id), indent=2)


@mcp.tool()
def mark_invoice_sent(invoice_id: str) -> str:
    """Mark an invoice as sent."""
    return json.dumps(_c().mark_invoice_sent(invoice_id), indent=2)


# ── Contacts ───────────────────────────────────────────────────────────────────


@mcp.tool()
def list_contacts(
    limit: ListLimit = 50,
    offset: ListOffset = 0,
    page: LegacyPage | None = None,
    page_size: ListLimit | None = None,
) -> str:
    """List all contacts."""
    limit, offset = _legacy_pagination(limit, offset, page, page_size)
    return json.dumps(_c().list_contacts(limit=limit, offset=offset), indent=2)


@mcp.tool()
def get_contact(contact_id: str) -> str:
    """Get a contact by ID."""
    return json.dumps(_c().get_contact(contact_id), indent=2)


@mcp.tool()
def create_contact(
    first_name: str = "",
    last_name: str = "",
    email: str = "",
    phone: str = "",
    company: str = "",
    fields_json: str = "",
) -> str:
    """Create a new contact."""
    data = _fields(fields_json)
    if first_name:
        data["firstName"] = first_name
    if last_name:
        data["lastName"] = last_name
    if email:
        data["email"] = email
    if phone:
        data["phone"] = phone
    if company:
        data["company"] = company
    return json.dumps(_c().create_contact(**data), indent=2)


@mcp.tool()
def update_contact(
    contact_id: str,
    first_name: str = "",
    last_name: str = "",
    email: str = "",
    phone: str = "",
    company: str = "",
    fields_json: str = "",
) -> str:
    """Update a contact."""
    data = _fields(fields_json)
    if first_name:
        data["firstName"] = first_name
    if last_name:
        data["lastName"] = last_name
    if email:
        data["email"] = email
    if phone:
        data["phone"] = phone
    if company:
        data["company"] = company
    return json.dumps(_c().update_contact(contact_id, **data), indent=2)


@mcp.tool()
def get_contact_addresses(
    contact_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """Get all addresses for a contact."""
    return json.dumps(
        _c().get_contact_addresses(contact_id, limit=limit, offset=offset), indent=2
    )


@mcp.tool()
def get_contact_emails(
    contact_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """Get all email addresses for a contact."""
    return json.dumps(
        _c().get_contact_emails(contact_id, limit=limit, offset=offset), indent=2
    )


@mcp.tool()
def get_contact_phones(
    contact_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """Get all phone numbers for a contact."""
    return json.dumps(
        _c().get_contact_phones(contact_id, limit=limit, offset=offset), indent=2
    )


@mcp.tool()
def get_contact_projects(
    contact_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """Get all projects associated with a contact."""
    return json.dumps(
        _c().get_contact_projects(contact_id, limit=limit, offset=offset), indent=2
    )


@mcp.tool()
def get_countries() -> str:
    """Get the list of available countries for contact addresses."""
    return json.dumps(_c().get_countries(), indent=2)


@mcp.tool()
def remove_tag_from_contacts(tag_name: str, confirm: bool = False) -> str:
    """Remove a tag from all contacts that have it.

    DESTRUCTIVE — removes the tag from every contact in the org that has it. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "remove_tag_from_contacts",
            "remove_tag_from_contacts requires confirm=True. This removes the tag from ALL matching contacts. Confirm with the user before proceeding.",
        )
    return json.dumps(_c().remove_tag_from_contacts(tag_name), indent=2)


# ── Tasks ──────────────────────────────────────────────────────────────────────


@mcp.tool()
def list_tasks(
    limit: ListLimit = 50,
    offset: ListOffset = 0,
    page: LegacyPage | None = None,
    page_size: ListLimit | None = None,
) -> str:
    """List all tasks across all projects."""
    limit, offset = _legacy_pagination(limit, offset, page, page_size)
    return json.dumps(_c().list_tasks(limit=limit, offset=offset), indent=2)


@mcp.tool()
def list_project_tasks(
    project_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """List all tasks on a specific project."""
    return json.dumps(
        _c().list_project_tasks(project_id, limit=limit, offset=offset), indent=2
    )


@mcp.tool()
def get_task(task_id: str) -> str:
    """Get a task by ID."""
    return json.dumps(_c().get_task(task_id), indent=2)


@mcp.tool()
def create_task(
    body: str = "",
    due_date: str = "",
    project_id: str = "",
    assignee_id: str = "",
    fields_json: str = "",
) -> str:
    """Create a new task."""
    data = _fields(fields_json)
    if body:
        data["body"] = body
    if due_date:
        data["dueDate"] = due_date
    if project_id:
        data["projectId"] = project_id
    if assignee_id:
        data["assigneeId"] = assignee_id
    return json.dumps(_c().create_task(**data), indent=2)


@mcp.tool()
def update_task(
    task_id: str,
    body: str = "",
    due_date: str = "",
    fields_json: str = "",
) -> str:
    """Update a task."""
    data = _fields(fields_json)
    if body:
        data["body"] = body
    if due_date:
        data["dueDate"] = due_date
    return json.dumps(_c().update_task(task_id, **data), indent=2)


@mcp.tool()
def delete_task(task_id: str, confirm: bool = False) -> str:
    """Delete a task.

    DESTRUCTIVE. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "delete_task",
            "delete_task requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(_c().delete_task(task_id), indent=2)


@mcp.tool()
def complete_task(task_id: str) -> str:
    """Mark a task as complete."""
    return json.dumps(_c().complete_task(task_id), indent=2)


@mcp.tool()
def incomplete_task(task_id: str) -> str:
    """Mark a completed task as incomplete."""
    return json.dumps(_c().incomplete_task(task_id), indent=2)


@mcp.tool()
def assign_task(task_id: str, assignee_id: str) -> str:
    """Assign a task to a user."""
    return json.dumps(_c().assign_task(task_id, assignee_id), indent=2)


@mcp.tool()
def pin_task(task_id: str) -> str:
    """Pin a task."""
    return json.dumps(_c().pin_task(task_id), indent=2)


@mcp.tool()
def unpin_task(task_id: str) -> str:
    """Unpin a task."""
    return json.dumps(_c().unpin_task(task_id), indent=2)


@mcp.tool()
def snooze_task(task_id: str, due_date: str) -> str:
    """Snooze a task until a future date (ISO 8601 format)."""
    return json.dumps(_c().snooze_task(task_id, due_date), indent=2)


# ── Notes ──────────────────────────────────────────────────────────────────────


@mcp.tool()
def list_notes(
    limit: ListLimit = 50,
    offset: ListOffset = 0,
    page: LegacyPage | None = None,
    page_size: ListLimit | None = None,
) -> str:
    """List all notes across all projects."""
    limit, offset = _legacy_pagination(limit, offset, page, page_size)
    return json.dumps(_c().list_notes(limit=limit, offset=offset), indent=2)


@mcp.tool()
def get_note(note_id: str) -> str:
    """Get a note by ID."""
    return json.dumps(_c().get_note(note_id), indent=2)


@mcp.tool()
def create_note(
    body: str = "",
    project_id: str = "",
    fields_json: str = "",
) -> str:
    """Create a new note."""
    data = _fields(fields_json)
    if body:
        data["body"] = body
    if project_id:
        data["projectId"] = project_id
    return json.dumps(_c().create_note(**data), indent=2)


@mcp.tool()
def update_note(note_id: str, body: str = "", fields_json: str = "") -> str:
    """Update a note."""
    data = _fields(fields_json)
    if body:
        data["body"] = body
    return json.dumps(_c().update_note(note_id, **data), indent=2)


@mcp.tool()
def pin_note(note_id: str) -> str:
    """Pin a note."""
    return json.dumps(_c().pin_note(note_id), indent=2)


@mcp.tool()
def unpin_note(note_id: str) -> str:
    """Unpin a note."""
    return json.dumps(_c().unpin_note(note_id), indent=2)


@mcp.tool()
def list_note_comments(
    note_id: str,
    limit: ListLimit = 50,
    offset: ListOffset = 0,
    order_by_descending: bool = True,
) -> str:
    """List note comments, newest first by default."""
    return json.dumps(
        _c().list_note_comments(
            note_id,
            limit=limit,
            offset=offset,
            order_by_descending=order_by_descending,
        ),
        indent=2,
    )


@mcp.tool()
def get_note_comment(note_id: str, comment_id: str) -> str:
    """Get a specific comment on a note."""
    return json.dumps(_c().get_note_comment(note_id, comment_id), indent=2)


@mcp.tool()
def create_note_comment(note_id: str, body: str = "", fields_json: str = "") -> str:
    """Add a comment to a note."""
    data = _fields(fields_json)
    if body:
        data["body"] = body
    return json.dumps(_c().create_note_comment(note_id, **data), indent=2)


@mcp.tool()
def update_note_comment(
    note_id: str,
    comment_id: str,
    body: str = "",
    fields_json: str = "",
) -> str:
    """Update a comment on a note."""
    data = _fields(fields_json)
    if body:
        data["body"] = body
    return json.dumps(_c().update_note_comment(note_id, comment_id, **data), indent=2)


@mcp.tool()
def remove_tag_from_notes(tag_name: str, confirm: bool = False) -> str:
    """Remove a tag from all notes that have it.

    DESTRUCTIVE — removes the tag from every note in the org that has it. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "remove_tag_from_notes",
            "remove_tag_from_notes requires confirm=True. This removes the tag from ALL matching notes. Confirm with the user before proceeding.",
        )
    return json.dumps(_c().remove_tag_from_notes(tag_name), indent=2)


# ── Documents ──────────────────────────────────────────────────────────────────


@mcp.tool()
def list_documents(
    limit: ListLimit = 50,
    offset: ListOffset = 0,
    page: LegacyPage | None = None,
    page_size: ListLimit | None = None,
) -> str:
    """List all documents."""
    limit, offset = _legacy_pagination(limit, offset, page, page_size)
    return json.dumps(_c().list_documents(limit=limit, offset=offset), indent=2)


@mcp.tool()
def get_document(document_id: str) -> str:
    """Get a document by ID."""
    return json.dumps(_c().get_document(document_id), indent=2)


@mcp.tool()
def create_document(
    name: str = "",
    folder_id: str = "",
    fields_json: str = "",
) -> str:
    """Create a new document record."""
    data = _fields(fields_json)
    if name:
        data["name"] = name
    if folder_id:
        data["folderId"] = folder_id
    return json.dumps(_c().create_document(**data), indent=2)


@mcp.tool()
def update_document(
    document_id: str,
    name: str = "",
    folder_id: str = "",
    fields_json: str = "",
) -> str:
    """Update a document's metadata."""
    data = _fields(fields_json)
    if name:
        data["name"] = name
    if folder_id:
        data["folderId"] = folder_id
    return json.dumps(_c().update_document(document_id, **data), indent=2)


@mcp.tool()
def delete_document(document_id: str, confirm: bool = False) -> str:
    """Delete a document.

    DESTRUCTIVE. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "delete_document",
            "delete_document requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(_c().delete_document(document_id), indent=2)


@mcp.tool()
def get_document_download_locator(document_id: str) -> str:
    """Get the download URL/locator for a document."""
    return json.dumps(_c().get_document_download_locator(document_id), indent=2)


@mcp.tool()
def add_document_revision(document_id: str, fields_json: str = "") -> str:
    """Add a new revision to a document."""
    data = _fields(fields_json)
    return json.dumps(_c().add_document_revision(document_id, **data), indent=2)


@mcp.tool()
def lock_document(document_id: str) -> str:
    """Lock a document to prevent editing."""
    return json.dumps(_c().lock_document(document_id), indent=2)


@mcp.tool()
def unlock_document(document_id: str) -> str:
    """Unlock a document to allow editing."""
    return json.dumps(_c().unlock_document(document_id), indent=2)


@mcp.tool()
def move_documents(document_ids_csv: str, folder_id: str) -> str:
    """Move documents to a folder. document_ids_csv is a comma-separated list of document IDs."""
    doc_ids = [d.strip() for d in document_ids_csv.split(",") if d.strip()]
    return json.dumps(_c().move_documents(doc_ids, folder_id), indent=2)


@mcp.tool()
def copy_documents(document_ids_csv: str, folder_id: str) -> str:
    """Copy documents to a folder. document_ids_csv is a comma-separated list of document IDs."""
    doc_ids = [d.strip() for d in document_ids_csv.split(",") if d.strip()]
    return json.dumps(_c().copy_documents(doc_ids, folder_id), indent=2)


@mcp.tool()
def batch_upload_documents(fields_json: str) -> str:
    """Initiate a batch document upload. fields_json is a JSON object with upload details."""
    data = _fields(fields_json)
    return json.dumps(_c().batch_upload_documents(**data), indent=2)


@mcp.tool()
def confirm_batch_upload(fields_json: str) -> str:
    """Confirm a batch document upload. fields_json is a JSON object."""
    data = _fields(fields_json)
    return json.dumps(_c().confirm_batch_upload(**data), indent=2)


@mcp.tool()
def batch_download_documents(document_ids_csv: str) -> str:
    """Request a batch download of documents. document_ids_csv is comma-separated document IDs."""
    doc_ids = [d.strip() for d in document_ids_csv.split(",") if d.strip()]
    return json.dumps(_c().batch_download_documents(doc_ids), indent=2)


@mcp.tool()
def search_documents(
    query: str,
    project_id: str,
    limit: ListLimit = 50,
    offset: ListOffset = 0,
) -> str:
    """Search a project's documents by query string."""
    return json.dumps(
        _c().search_documents(
            query=query,
            project_id=project_id,
            limit=limit,
            offset=offset,
        ),
        indent=2,
    )


@mcp.tool()
def add_document_to_project(project_id: str, document_id: str) -> str:
    """Associate a document with a project."""
    return json.dumps(_c().add_document_to_project(project_id, document_id), indent=2)


@mcp.tool()
def remove_tag_from_documents(tag_name: str, confirm: bool = False) -> str:
    """Remove a tag from all documents that have it.

    DESTRUCTIVE — removes the tag from every document in the org that has it. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "remove_tag_from_documents",
            "remove_tag_from_documents requires confirm=True. This removes the tag from ALL matching documents. Confirm with the user before proceeding.",
        )
    return json.dumps(_c().remove_tag_from_documents(tag_name), indent=2)


@mcp.tool()
def list_recently_opened_documents(
    limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """List recently opened documents for the current user."""
    return json.dumps(
        _c().list_recently_opened_documents(limit=limit, offset=offset), indent=2
    )


# ── Folders ────────────────────────────────────────────────────────────────────


@mcp.tool()
def list_folders(
    limit: ListLimit = 50,
    offset: ListOffset = 0,
    ascending_order: bool = False,
    sort_by_name: bool = False,
    page: LegacyPage | None = None,
    page_size: ListLimit | None = None,
) -> str:
    """List document folders newest first, optionally sorting by name."""
    limit, offset = _legacy_pagination(limit, offset, page, page_size)
    return json.dumps(
        _c().list_folders(
            limit=limit,
            offset=offset,
            ascending_order=ascending_order,
            sort_by_name=sort_by_name,
        ),
        indent=2,
    )


@mcp.tool()
def get_folder(folder_id: str) -> str:
    """Get a folder by ID."""
    return json.dumps(_c().get_folder(folder_id), indent=2)


@mcp.tool()
def create_folder(
    name: str = "",
    parent_folder_id: str = "",
    fields_json: str = "",
) -> str:
    """Create a new document folder."""
    data = _fields(fields_json)
    if name:
        data["name"] = name
    if parent_folder_id:
        data["parentFolderId"] = parent_folder_id
    return json.dumps(_c().create_folder(**data), indent=2)


@mcp.tool()
def update_folder(folder_id: str, name: str = "", fields_json: str = "") -> str:
    """Update a document folder."""
    data = _fields(fields_json)
    if name:
        data["name"] = name
    return json.dumps(_c().update_folder(folder_id, **data), indent=2)


@mcp.tool()
def delete_folder(folder_id: str, confirm: bool = False) -> str:
    """Delete a document folder.

    DESTRUCTIVE. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "delete_folder",
            "delete_folder requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(_c().delete_folder(folder_id), indent=2)


# ── Billing ────────────────────────────────────────────────────────────────────


@mcp.tool()
def get_org_billing_codes() -> str:
    """Get all available billing codes for the organisation."""
    return json.dumps(_c().get_org_billing_codes(), indent=2)


@mcp.tool()
def get_org_billing_settings() -> str:
    """Get the organisation's billing settings."""
    return json.dumps(_c().get_org_billing_settings(), indent=2)


@mcp.tool()
def get_project_billing_vitals(project_id: str) -> str:
    """Get billing vitals (summary) for a project."""
    return json.dumps(_c().get_project_billing_vitals(project_id), indent=2)


@mcp.tool()
def get_project_billing_settings(project_id: str) -> str:
    """Get billing settings for a project."""
    return json.dumps(_c().get_project_billing_settings(project_id), indent=2)


@mcp.tool()
def get_project_billing_codes(project_id: str) -> str:
    """Get available billing codes for a project."""
    return json.dumps(_c().get_project_billing_codes(project_id), indent=2)


@mcp.tool()
def get_project_transactions(
    project_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """Get all billing transactions for a project."""
    return json.dumps(
        _c().get_project_transactions(project_id, limit=limit, offset=offset),
        indent=2,
    )


@mcp.tool()
def get_project_funds(project_id: str) -> str:
    """Get trust/retainer fund balances for a project."""
    return json.dumps(_c().get_project_funds(project_id), indent=2)


@mcp.tool()
def get_project_fund_transactions(
    project_id: str, limit: ListLimit = 50, offset: ListOffset = 0
) -> str:
    """Get trust/retainer fund transaction history for a project."""
    return json.dumps(
        _c().get_project_fund_transactions(project_id, limit=limit, offset=offset),
        indent=2,
    )


@mcp.tool()
def get_billing_item(project_id: str, billing_item_id: str) -> str:
    """Get a specific billing item on a project."""
    return json.dumps(_c().get_billing_item(project_id, billing_item_id), indent=2)


@mcp.tool()
def create_billing_item(
    project_id: str,
    description: str = "",
    amount: str = "",
    rate: str = "",
    hours: str = "",
    fields_json: str = "",
    confirm: bool = False,
) -> str:
    """Create a billing item (time entry or expense) on a project.

    FINANCIAL WRITE. You MUST set confirm=True to proceed.
    Confirm billing details with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "create_billing_item",
            "create_billing_item requires confirm=True. Confirm billing details with the user before proceeding.",
        )
    data = _fields(fields_json)
    if description:
        data["description"] = description
    if amount:
        data["amount"] = float(amount)
    if rate:
        data["rate"] = float(rate)
    if hours:
        data["hours"] = float(hours)
    return json.dumps(_c().create_billing_item(project_id, **data), indent=2)


@mcp.tool()
def update_billing_item(
    project_id: str,
    billing_item_id: str,
    description: str = "",
    amount: str = "",
    fields_json: str = "",
    confirm: bool = False,
) -> str:
    """Update a billing item on a project.

    FINANCIAL WRITE. You MUST set confirm=True to proceed.
    Confirm billing details with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "update_billing_item",
            "update_billing_item requires confirm=True. Confirm billing details with the user before proceeding.",
        )
    data = _fields(fields_json)
    if description:
        data["description"] = description
    if amount:
        data["amount"] = float(amount)
    return json.dumps(
        _c().update_billing_item(project_id, billing_item_id, **data), indent=2
    )


@mcp.tool()
def delete_billing_item(billing_item_id: str, confirm: bool = False) -> str:
    """Delete a billing item.

    FINANCIAL WRITE / DESTRUCTIVE. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "delete_billing_item",
            "delete_billing_item requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(_c().delete_billing_item(billing_item_id), indent=2)


@mcp.tool()
def create_payment(
    project_id: str,
    amount: str = "",
    date: str = "",
    description: str = "",
    fields_json: str = "",
    confirm: bool = False,
) -> str:
    """Record a payment on a project.

    FINANCIAL WRITE. You MUST set confirm=True to proceed.
    Confirm the payment amount and project with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "create_payment",
            "create_payment requires confirm=True. Confirm payment details with the user before proceeding.",
        )
    data = _fields(fields_json)
    if amount:
        data["amount"] = float(amount)
    if date:
        data["date"] = date
    if description:
        data["description"] = description
    return json.dumps(_c().create_payment(project_id, **data), indent=2)


@mcp.tool()
def create_payment_and_apply(
    project_id: str,
    amount: str = "",
    invoice_id: str = "",
    fields_json: str = "",
    confirm: bool = False,
) -> str:
    """Record a payment and apply it to an invoice.

    FINANCIAL WRITE. You MUST set confirm=True to proceed.
    Confirm the payment amount, project, and invoice with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "create_payment_and_apply",
            "create_payment_and_apply requires confirm=True. Confirm payment details with the user before proceeding.",
        )
    data = _fields(fields_json)
    if amount:
        data["amount"] = float(amount)
    if invoice_id:
        data["invoiceId"] = invoice_id
    return json.dumps(_c().create_payment_and_apply(project_id, **data), indent=2)


@mcp.tool()
def get_payment_link(project_id: str) -> str:
    """Get the online payment link for a project."""
    return json.dumps(_c().get_payment_link(project_id), indent=2)


@mcp.tool()
def get_org_rate_schedules() -> str:
    """Get all rate schedules for the organisation."""
    return json.dumps(_c().get_org_rate_schedules(), indent=2)


@mcp.tool()
def set_project_rate_schedule(project_id: str, rate_schedule_id: str) -> str:
    """Set the rate schedule for a project."""
    return json.dumps(
        _c().set_project_rate_schedule(project_id, rate_schedule_id), indent=2
    )


# ── Webhooks ───────────────────────────────────────────────────────────────────


@mcp.tool()
def list_webhook_events() -> str:
    """List all available webhook event types."""
    return json.dumps(_c().list_webhook_events(), indent=2)


@mcp.tool()
def list_webhook_subscriptions() -> str:
    """List all active webhook subscriptions."""
    return json.dumps(_c().list_webhook_subscriptions(), indent=2)


@mcp.tool()
def get_webhook_subscription(subscription_id: str) -> str:
    """Get a specific webhook subscription."""
    return json.dumps(_c().get_webhook_subscription(subscription_id), indent=2)


@mcp.tool()
def create_webhook_subscription(
    event_name: str,
    target_url: str,
    fields_json: str = "",
) -> str:
    """Create a webhook subscription for a Filevine event."""
    data = _fields(fields_json)
    from filevine_mcp.client import _validate_webhook_fields

    _validate_webhook_fields(data)
    validate_public_https(target_url)
    return json.dumps(
        _c().create_webhook_subscription(event_name, target_url, **data), indent=2
    )


@mcp.tool()
def update_webhook_subscription(
    subscription_id: str,
    target_url: str = "",
    fields_json: str = "",
) -> str:
    """Update a webhook subscription."""
    data = _fields(fields_json)
    from filevine_mcp.client import _validate_webhook_fields

    _validate_webhook_fields(data)
    if target_url:
        validate_public_https(target_url)
        data["targetUrl"] = target_url
    return json.dumps(
        _c().update_webhook_subscription(subscription_id, **data), indent=2
    )


@mcp.tool()
def delete_webhook_subscription(subscription_id: str, confirm: bool = False) -> str:
    """Delete a webhook subscription.

    DESTRUCTIVE. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "delete_webhook_subscription",
            "delete_webhook_subscription requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(_c().delete_webhook_subscription(subscription_id), indent=2)


# ── Project Types ──────────────────────────────────────────────────────────────


@mcp.tool()
def list_project_types(limit: ListLimit = 50, offset: ListOffset = 0) -> str:
    """List all project (matter) types configured in the organisation."""
    return json.dumps(_c().list_project_types(limit=limit, offset=offset), indent=2)


@mcp.tool()
def get_project_type(project_type_id: str) -> str:
    """Get a specific project type by ID."""
    return json.dumps(_c().get_project_type(project_type_id), indent=2)


# ── Document Series ────────────────────────────────────────────────────────────


@mcp.tool()
def list_document_series(limit: ListLimit = 50, last_id: ListOffset = 0) -> str:
    """List all document series templates."""
    return json.dumps(_c().list_document_series(limit=limit, last_id=last_id), indent=2)


@mcp.tool()
def get_document_series(series_id: str) -> str:
    """Get a document series template by ID."""
    return json.dumps(_c().get_document_series(series_id), indent=2)


# ── Reports ────────────────────────────────────────────────────────────────────


@mcp.tool()
def list_reports(limit: ListLimit = 50, offset: ListOffset = 0) -> str:
    """List all available reports."""
    return json.dumps(_c().list_reports(limit=limit, offset=offset), indent=2)


@mcp.tool()
def get_report(report_id: str) -> str:
    """Get a specific report by ID."""
    return json.dumps(_c().get_report(report_id), indent=2)


# ── Share Links ────────────────────────────────────────────────────────────────


@mcp.tool()
def list_share_links(limit: ListLimit = 50, last_key: str = "") -> str:
    """List all document share links."""
    return json.dumps(_c().list_share_links(limit=limit, last_key=last_key), indent=2)


@mcp.tool()
def get_share_link(link_id: str) -> str:
    """Get a specific share link."""
    return json.dumps(_c().get_share_link(link_id), indent=2)


@mcp.tool()
def create_share_link(fields_json: str) -> str:
    """Create a document share link. fields_json is a JSON object."""
    data = _fields(fields_json)
    return json.dumps(_c().create_share_link(**data), indent=2)


@mcp.tool()
def delete_share_link(link_id: str, confirm: bool = False) -> str:
    """Delete a share link.

    DESTRUCTIVE. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "delete_share_link",
            "delete_share_link requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(_c().delete_share_link(link_id), indent=2)


# ── Mailroom ───────────────────────────────────────────────────────────────────


@mcp.tool()
def list_mailroom(limit: ListLimit = 50, offset: ListOffset = 0) -> str:
    """List all items in the mailroom."""
    return json.dumps(_c().list_mailroom(limit=limit, offset=offset), indent=2)


@mcp.tool()
def create_mailroom_item(fields_json: str) -> str:
    """Add an item to the mailroom. fields_json is a JSON object."""
    data = _fields(fields_json)
    return json.dumps(_c().create_mailroom_item(**data), indent=2)


# ── Teams ──────────────────────────────────────────────────────────────────────


@mcp.tool()
def list_teams() -> str:
    """List all teams in the organisation."""
    return json.dumps(_c().list_teams(), indent=2)


@mcp.tool()
def get_team(team_id: str) -> str:
    """Get a team by ID."""
    return json.dumps(_c().get_team(team_id), indent=2)


@mcp.tool()
def create_team(name: str = "", fields_json: str = "") -> str:
    """Create a new team."""
    data = _fields(fields_json)
    if name:
        data["name"] = name
    return json.dumps(_c().create_team(**data), indent=2)


@mcp.tool()
def delete_team(team_id: str, confirm: bool = False) -> str:
    """Delete a team.

    DESTRUCTIVE. You MUST set confirm=True to proceed.
    Confirm with the user before calling this tool with confirm=True.
    """
    if not confirm:
        return _confirmation_required(
            "delete_team",
            "delete_team requires confirm=True. Confirm this action with the user before proceeding.",
        )
    return json.dumps(_c().delete_team(team_id), indent=2)


@mcp.tool()
def list_project_teams(project_id: str) -> str:
    """List all teams assigned to a project."""
    return json.dumps(_c().list_project_teams(project_id), indent=2)


# ── Reference Data ─────────────────────────────────────────────────────────────


@mcp.tool()
def list_classifications() -> str:
    """List all document classification categories."""
    return json.dumps(_c().list_classifications(), indent=2)


@mcp.tool()
def create_hashtag(hashtag: str, fields_json: str = "") -> str:
    """Create a hashtag for use in notes and tasks. hashtag is the tag name (without #)."""
    data = _fields(fields_json)
    return json.dumps(_c().create_hashtag(hashtag, **data), indent=2)


# ── Resources ─────────────────────────────────────────────────────────────────


@mcp.resource("filevine://project_types", mime_type="application/json")
def project_types_resource() -> str:
    """All project (matter) types configured in this Filevine organisation — read-only reference data."""
    return json.dumps(_c().list_project_types(), indent=2)


@mcp.resource("filevine://classifications", mime_type="application/json")
def classifications_resource() -> str:
    """All document classification categories configured in this Filevine organisation — read-only reference data."""
    return json.dumps(_c().list_classifications(), indent=2)


@mcp.resource("filevine://security-notes", mime_type="text/markdown")
def security_notes_resource() -> str:
    """Security posture documentation for this Filevine MCP server."""
    return """\
# Filevine MCP — Security Notes

## Confirmation-Gated Operations

These 21 tools require `confirm=True`. Present the details and obtain explicit
user confirmation for each action before calling the tool. Never auto-confirm.
If the tool refuses an unconfirmed action, relay the error and ask before retrying.

### Destructive Operations (15 tools)
These archive projects, delete records or remove associations:

- `archive_project` — archive a project (matter)
- `remove_contact_from_project` — remove a contact from a project
- `delete_collection_item` — delete a collection section item
- `remove_project_team_member` — remove a team member from a project
- `delete_invoice` — permanently delete an invoice
- `remove_tag_from_contacts` — bulk-remove a tag from contacts
- `delete_task` — delete a task
- `remove_tag_from_notes` — bulk-remove a tag from notes
- `delete_document` — delete a document
- `remove_tag_from_documents` — bulk-remove a tag from documents
- `delete_folder` — delete a folder
- `delete_billing_item` — delete a billing line item
- `delete_webhook_subscription` — delete a webhook subscription
- `delete_share_link` — delete a share link
- `delete_team` — delete a team

### Financial Operations (6 tools)
These create or modify financial records:

- `finalize_invoice` — finalize (lock) an invoice
- `approve_invoice` — approve an invoice for payment
- `create_billing_item` — create a billing line item
- `update_billing_item` — update a billing line item
- `create_payment` — record a payment
- `create_payment_and_apply` — record and apply a payment to an invoice

Ask before other financial writes too. The tools to create an invoice, update it
or mark it sent have no confirmation flag.
"""


# ── Prompts ───────────────────────────────────────────────────────────────────


@mcp.prompt()
def daily_briefing() -> str:
    """Morning briefing: open projects needing attention, overdue tasks, and pending billing."""
    return """You are a legal assistant. Run a morning briefing using the Filevine tools:

1. Use `list_projects()` to identify active projects and recent changes.
2. Use `list_tasks()` to flag overdue open tasks. Page through both lists.
3. For each active project, substitute its ID for the project variable below.
   Check `list_project_deadlines(project_id=project)` for deadlines in the next seven days.
4. Review `get_project_billing_vitals(project_id=project)` for billing totals and
   `get_project_invoices(project_id=project)` for pending invoices.
   Billing summaries cannot enumerate unbilled items. Report missing amounts as unknown.
5. Rank actions by urgency. Include project names, tasks, due dates and available amounts.
   Flag incomplete coverage if any pages or project details are unavailable."""


@mcp.prompt()
def intake_triage(project_id: str) -> str:
    """Triage a new or recently opened project: review contacts, tasks, documents, and billing setup."""
    return f"""Triage project {project_id} to ensure it is properly set up:

1. Check type and status with `get_project(project_id={project_id!r})` and assignments with
   `get_project_team(project_id={project_id!r})`.
2. Use `get_project_contacts(project_id={project_id!r})` to check for a linked client.
3. Review `list_project_tasks(project_id={project_id!r})` for missing intake tasks.
4. Search for each required document by its actual title or a relevant keyword, for example
   `search_documents(query='intake', project_id={project_id!r})`. If no search term is known,
   ask for one. A search miss does not prove a document is absent.
5. Check `list_project_notes(project_id={project_id!r})` for intake flags and
   `get_project_billing_settings(project_id={project_id!r})` for billing setup.

Output one checklist line per item (✅ complete, ⚠️ needs attention, ❌ missing).
Mark unverified items as needing attention.
Before any destructive or financial action, show the details and obtain explicit approval.
See filevine://security-notes for the tools that require confirmation. Never auto-confirm."""


@mcp.prompt()
def billing_workflow(project_id: str) -> str:
    """Review project billing and obtain approval for each financial write."""
    return f"""Review billing for project {project_id}:

1. Check rates and codes with `get_project_billing_settings(project_id={project_id!r})`
   and `get_project_billing_codes(project_id={project_id!r})`.
2. Read `get_project_billing_vitals(project_id={project_id!r})` for a summary.
   This server cannot enumerate billing items. Only look up a known item with
   `get_billing_item(project_id={project_id!r}, billing_item_id=item)`.
   If IDs or totals are missing, request them and report the gap. Never infer zero unbilled work.
3. Page through `get_project_invoices(project_id={project_id!r}, limit=50, offset=0)` to find drafts.
   Advance the offset by the number returned. Report any incomplete invoice list.
   If the invoice ID is unknown, ask for it before any invoice action.

Stop after the review unless the user requests a write. Show the exact details and
wait for explicit approval before each action. Replace placeholders with verified values.
Use these examples only after approval, and report each result before continuing:

- Add a line item with `create_billing_item(project_id={project_id!r}, description=text, amount=amount, confirm=True)`.
- Lock a draft with `finalize_invoice(project_id={project_id!r}, invoice_id=invoice, confirm=True)`.
- Approve it with `approve_invoice(invoice_id=invoice, confirm=True)`.
- Record a payment with `create_payment(project_id={project_id!r}, amount=amount, confirm=True)`
  or apply it directly with `create_payment_and_apply(project_id={project_id!r}, amount=amount, invoice_id=invoice, confirm=True)`.

Only pass the confirmation flag to tools that accept it (see filevine://security-notes).
The tools to create, update or mark an invoice sent lack that flag. Still ask for approval."""


STREAMABLE_HTTP_TRANSPORT = "streamable-http"


def _requested_transport() -> str:
    return os.environ.get("FILEVINE_MCP_TRANSPORT", "stdio").strip().lower() or "stdio"


def _host() -> str:
    return os.environ.get("FILEVINE_MCP_HOST", "127.0.0.1").strip() or "127.0.0.1"


def _port() -> int:
    raw = os.environ.get("PORT", "8080").strip()
    try:
        return int(raw)
    except ValueError as exc:
        raise SystemExit(f"PORT must be an integer, got {raw!r}") from exc


def _transport_security() -> TransportSecuritySettings | None:
    if _host() in ("127.0.0.1", "localhost", "::1"):
        return None
    allowed_hosts = [
        value.strip()
        for value in os.environ.get("FILEVINE_MCP_ALLOWED_HOSTS", "").split(",")
        if value.strip()
    ]
    if not allowed_hosts:
        raise SystemExit(
            "FILEVINE_MCP_ALLOWED_HOSTS is required for a non-loopback FILEVINE_MCP_HOST."
        )
    allowed_origins = [
        value.strip()
        for value in os.environ.get("FILEVINE_MCP_ALLOWED_ORIGINS", "").split(",")
        if value.strip()
    ]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
    )


def create_serve_app() -> Starlette:
    """Build the stateless MCP HTTP app with SDK transport security."""
    return mcp.streamable_http_app(
        streamable_http_path="/mcp",
        host=_host(),
        stateless_http=True,
        transport_security=_transport_security(),
    )


async def _serve_streamable_http() -> None:
    import uvicorn

    config = uvicorn.Config(
        create_serve_app(),
        host=_host(),
        port=_port(),
        access_log=False,
    )
    await uvicorn.Server(config).serve()


def main():
    transport = _requested_transport()
    if transport == "stdio":
        mcp.run()
        return
    if transport == STREAMABLE_HTTP_TRANSPORT:
        asyncio.run(_serve_streamable_http())
        return
    raise SystemExit(
        "Unsupported FILEVINE_MCP_TRANSPORT "
        f"{transport!r}; expected 'stdio' or '{STREAMABLE_HTTP_TRANSPORT}'."
    )


if __name__ == "__main__":
    main()

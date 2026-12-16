"""Describe Filevine fields and derive discovery metadata from registered schemas."""

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
LIMIT_HELP = f"Records per call, default {DEFAULT_LIMIT}, maximum {MAX_LIMIT}."

PARAMETER_HELP = {
    "project_id": "Project ID from list_projects.",
    "project_type_id": "Type ID from list_project_types.",
    "project_contact_id": "Association ID from get_project_contacts, distinct from the contact ID.",
    "contact_id": "Contact ID from list_contacts.",
    "user_id": "User ID from list_users or get_current_user.",
    "assignee_id": "Assigned user's ID from list_users.",
    "folder_id": "Folder ID from list_folders.",
    "parent_folder_id": "Parent ID from list_folders.",
    "document_id": "Document ID from list_documents or search_documents.",
    "document_ids_csv": "Comma-separated document IDs from list_documents or search_documents.",
    "team_id": "Team ID from list_teams.",
    "subscription_id": "Subscription ID from list_webhook_subscriptions.",
    "event_name": "Event name from list_webhook_events.",
    "target_url": "Public HTTPS destination on an administrator-approved host.",
    "note_id": "Note ID from list_notes or list_project_notes.",
    "comment_id": "Comment ID from list_note_comments.",
    "deadline_id": "Deadline ID from list_project_deadlines.",
    "task_id": "Task ID from list_tasks or list_project_tasks.",
    "invoice_id": "Invoice ID from get_project_invoices.",
    "billing_item_id": "Known billing item ID from Filevine or the creation result.",
    "link_id": "Share link ID from list_share_links.",
    "rate_schedule_id": "Schedule ID from get_org_rate_schedules.",
    "report_id": "Report ID from list_reports.",
    "series_id": "Template ID from list_document_series.",
    "unique_id": "Item ID from list_collection_items.",
    "selector": "Form or collection selector from the project's Filevine configuration.",
    "fields_json": "Additional Filevine fields encoded as a JSON object.",
    "query": "Nonblank document title or relevant keyword.",
    "confirm": "Set true to authorize this specific change.",
    "name": "Record name in Filevine.",
    "title": "Appointment title.",
    "role": "Contact's role on the project.",
    "status": "Project status accepted by the organization.",
    "tag_name": "Existing tag to remove across matching records.",
    "hashtag": "Tag name without the leading hash.",
    "first_name": "Contact's given name.",
    "last_name": "Contact's family name.",
    "company": "Contact's organization.",
    "email": "Contact's email address.",
    "phone": "Contact's phone number including area code.",
    "body": "Text of the record or message.",
    "subject": "Subject of the email to log.",
    "description": "Description of the record or transaction.",
    "amount": "Decimal amount in the project's currency, without a currency symbol.",
    "hours": "Billable hours as a decimal number.",
    "rate": "Hourly rate as a decimal amount in the project's currency.",
    "date": "Payment date in YYYY-MM-DD format.",
    "due_date": "Due date in YYYY-MM-DD format or an ISO 8601 timestamp.",
    "start_date": "Start date in YYYY-MM-DD format or an ISO 8601 timestamp with zone.",
    "end_date": "End date in YYYY-MM-DD format or an ISO 8601 timestamp with zone.",
    "ascending_order": "Sort folders in ascending order.",
    "sort_by_name": "Sort folders by name.",
    "order_by_descending": "Return newest comments first.",
    "sort_by": "Filevine field to sort by.",
    "order_by": "Sort direction.",
    "page": "Legacy one-based page number. Overrides offset when supplied.",
    "page_size": f"Legacy override for limit. {LIMIT_HELP}",
    "last_id": "Last document series ID from the previous page. Start at zero.",
    "last_key": "Continuation key from the previous share links page. Omit on the first page.",
}


def describe_parameters(properties):
    for name, spec in properties.items():
        if not spec.get("description"):
            spec["description"] = PARAMETER_HELP[name]
    if "page_size" in properties:
        # This legacy override inherits limit when omitted. Advertising a fixed
        # default would cause clients to override a caller-supplied limit.
        properties["page_size"].pop("default", None)


# Match the more specific subject before a project or user that scopes it.
_GROUPS = {
    "billing": (
        "billing",
        "invoice",
        "payment",
        "rate_schedule",
        "fund",
        "transaction",
    ),
    "documents": ("document", "folder", "share_link", "batch_upload", "classification"),
    "tasks": ("task",),
    "contacts": ("contact", "countries"),
    "calendar": ("appointment", "deadline"),
    "notes": ("note", "hashtag"),
    "teams": ("team",),
    "webhooks": ("webhook",),
    "email": ("email", "mailroom"),
    "reports": ("report",),
    "users": ("user",),
    "projects": ("project", "collection"),
}
UNPAGED = {
    "list_classifications",
    "list_project_teams",
    "list_teams",
    "list_webhook_events",
    "list_webhook_subscriptions",
    "get_user_recent_projects",
    "get_countries",
    "get_org_billing_codes",
    "get_org_rate_schedules",
    "get_project_billing_codes",
    "get_project_funds",
}
PAGING_KEYS = {"limit", "offset", "page", "page_size", "last_id", "last_key"}


def tool_metadata(tool):
    """Expose effective paging bounds, including optional legacy overrides."""
    group = next(
        group for group, terms in _GROUPS.items() if any(t in tool.name for t in terms)
    )
    props = tool.input_schema["properties"]
    paging = None
    if "limit" in props:
        params = {}
        for key in sorted(PAGING_KEYS.intersection(props)):
            spec = props["limit"] if key == "page_size" else props[key]
            params[key] = {k: spec[k] for k in ("default", "maximum") if k in spec}
        paging = {
            "class": "PG-A" if tool.name == "search_documents" else "PG-B",
            "parameters": params,
        }
    elif tool.name in UNPAGED:
        paging = {"class": "PG-D", "parameters": {}}
    return {"group": group, "pagination": paging}


def operation(tool):
    if tool.annotations.read_only_hint:
        return "R"
    if tool.name == "archive_project" or tool.name.startswith(("delete_", "remove_")):
        return "D"
    return "W"

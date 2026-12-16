<p align="center"><a href="https://rosenadvertising.com/datalink/?utm_source=github&utm_medium=readme-banner&utm_campaign=filevine-mcp"><img src="https://image.rosenadvertising.com/datalink/readme-banner-v2.png" alt="Ask about hosting with DataLink by Rosen Advertising." width="100%"></a></p>

# Filevine MCP server

**Which invoices are on project 42?**

`get_project_invoices(project_id="42", limit=50, offset=0)`

A synthetic first page shows a draft invoice for $125.

```json
{
  "Items": [
    { "invoiceId": "17", "status": "Draft", "amount": 125, "currency": "USD" }
  ],
  "meta": {
    "returned": 1,
    "requested_limit": 50,
    "has_more": null,
    "next_offset": 1
  }
}
```

Continue at offset 1. A single page doesn’t establish the project balance.

## What it does

This [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server connects a legal team’s assistant to [Filevine](https://filevine.com).

- Review approaching deadlines, overdue tasks and pending invoices by project.
- Check who is linked to a matter and search its documents by title or keyword.
- Add notes, assign tasks, update records and manage project teams.
- Review billing summaries, finalize invoices and record payments.

[Ask about hosting with DataLink.](https://rosenadvertising.com/datalink/?utm_source=github&utm_medium=readme-banner&utm_campaign=filevine-mcp)

## Scope and limits

**147 live tools** (71 read · 60 write · 16 delete · 0 unavailable) · **3 prompts** · **6 fixed resources** and **1 schema template**.

Filevine calls a matter a project. The server can write and delete records, including deadlines. Archiving a project counts as a delete. Permissions depend on your Filevine account, organization and project access. Billing items can only be read by known ID. Empty invoices and missing amounts cannot establish zero unbilled work.

Most lists take `limit` (default 50, maximum 200) and `offset` (initially 0). Advance by the number returned until an empty page or a verified total. Some limits cap a vendor page locally, so a short page can be inconclusive. Document series and share links use `last_id` and `last_key`. For lists without page controls, report only what Filevine returned. Mark incomplete totals partial. Rate limits depend on Filevine. The server retries up to three times within a 60-second wait budget.

Source version **0.4.0** uses the Python MCP SDK `>=2.3,<3` and supports MCP 2026-07-28, with legacy client compatibility. Use the locked source checkout for these features. The earlier 0.3.0 package predates HTTP support.

## Install

You need Python 3.10+, [uv](https://docs.astral.sh/uv/), an MCP client and Filevine API access. Obtain client credentials and the organization ID from your Filevine administrator and a personal access token (PAT) for the intended user.

```bash
git clone https://github.com/RosenAdvertising/filevine-mcp.git
cd filevine-mcp
uv sync --locked
uv run --locked filevine-mcp-setup
```

### Configuration

Setup asks for the region, credentials and organization ID, contacts Filevine to test authorization, then saves the settings. Run setup and your MCP client under the same operating system account. The server also accepts environment variables. See [credential storage](#credential-storage) and [.env.example](.env.example).

| Variable                             | Required             | Default          | Purpose                                                                                                                      |
| ------------------------------------ | -------------------- | ---------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `FILEVINE_CLIENT_ID`                 | Yes (saved by setup) | Credential store | Filevine client ID.                                                                                                          |
| `FILEVINE_CLIENT_SECRET`             | Yes (saved by setup) | Credential store | Filevine client secret.                                                                                                      |
| `FILEVINE_PAT`                       | Yes (saved by setup) | Credential store | Filevine personal access token.                                                                                              |
| `FILEVINE_ORG_ID`                    | Yes (saved by setup) | Credential store | Filevine organization ID.                                                                                                    |
| `FILEVINE_REGION`                    | No                   | `us`             | Filevine region `us`, `ca` or `cjis`. Also resolved from the credential store.                                               |
| `FILEVINE_MCP_USE_KEYRING`           | No                   | `1`              | Set to `0` to skip the operating system keyring and use the environment and the `.env` file fallback.                        |
| `FILEVINE_ALLOWED_DESTINATION_HOSTS` | No                   | Unset            | Administrator allowlist for webhook destination hosts (see [Webhook destination allowlist](#webhook-destination-allowlist)). |

## Connect a client

### Usage with Claude Desktop

Add the server to Claude Desktop's configuration file (`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS, `%APPDATA%\Claude\claude_desktop_config.json` on Windows).

```json
{
  "mcpServers": {
    "filevine": {
      "command": "uv",
      "args": [
        "run",
        "--locked",
        "--directory",
        "/absolute/path/to/filevine-mcp",
        "filevine-mcp"
      ]
    }
  }
}
```

Replace `/absolute/path/to/filevine-mcp` with the path of your clone, then restart Claude Desktop. Any other stdio MCP client uses the same command and arguments.

### Claude Code

Run this in your clone after setup.

```bash
claude mcp add --transport stdio filevine -- uv run --locked --directory "$PWD" filevine-mcp
```

### Cursor

Merge this entry into `.cursor/mcp.json`. Use the absolute path to your clone.

```json
{
  "mcpServers": {
    "filevine": {
      "command": "uv",
      "args": [
        "run",
        "--locked",
        "--directory",
        "/absolute/path/to/filevine-mcp",
        "filevine-mcp"
      ]
    }
  }
}
```

### Codex

In `~/.codex/config.toml`, add this section and replace the path with your clone’s absolute path.

```toml
[mcp_servers.filevine]
command = "uv"
args = ["run", "--locked", "--directory", "/absolute/path/to/filevine-mcp", "filevine-mcp"]
```

## Verify

```bash
uv run --locked filevine-mcp-verify
```

This contacts Filevine to read the current user. A successful check prints `Filevine credentials verified.` Restart your client and try `get_current_user()`.

## Tools

Each tool publishes four standard MCP hints describing whether it is read-only, destructive, idempotent and open to external systems. Every tool here interacts with Filevine. An overwrite can be destructive and still count as a write. The last column identifies existing confirmation inputs.

<!-- tools:start -->

| Tool                             | Effect | Purpose                                                                | Requires `confirm` |
| -------------------------------- | ------ | ---------------------------------------------------------------------- | ------------------ |
| `add_contact_to_project`         | Write  | Add a contact to a project with an optional role                       | No                 |
| `add_document_revision`          | Write  | Add a new revision to a document                                       | No                 |
| `add_document_to_project`        | Write  | Associate a document with a project                                    | No                 |
| `add_email_to_project`           | Write  | Add an email record to a project                                       | No                 |
| `add_team_member_to_project`     | Write  | Add a team member to a project                                         | No                 |
| `approve_invoice`                | Write  | Approve an invoice                                                     | Yes                |
| `archive_project`                | Delete | Archive (soft-delete) a project                                        | Yes                |
| `assign_task`                    | Write  | Assign a task to a user                                                | No                 |
| `batch_download_documents`       | Write  | Request a batch download of documents                                  | No                 |
| `batch_upload_documents`         | Write  | Initiate a batch document upload                                       | No                 |
| `complete_task`                  | Write  | Mark a task as complete                                                | No                 |
| `confirm_batch_upload`           | Write  | Confirm a batch document upload                                        | No                 |
| `copy_documents`                 | Write  | Copy documents to a folder                                             | No                 |
| `create_billing_item`            | Write  | Create a billing item (time entry or expense) on a project             | Yes                |
| `create_collection_item`         | Write  | Create an item in a custom collection section                          | No                 |
| `create_contact`                 | Write  | Create a new contact                                                   | No                 |
| `create_document`                | Write  | Create a new document record                                           | No                 |
| `create_folder`                  | Write  | Create a new document folder                                           | No                 |
| `create_hashtag`                 | Write  | Create a hashtag for use in notes and tasks                            | No                 |
| `create_invoice`                 | Write  | Create an invoice for a project                                        | No                 |
| `create_mailroom_item`           | Write  | Add an item to the mailroom                                            | No                 |
| `create_note`                    | Write  | Create a new note                                                      | No                 |
| `create_note_comment`            | Write  | Add a comment to a note                                                | No                 |
| `create_payment`                 | Write  | Record a payment on a project                                          | Yes                |
| `create_payment_and_apply`       | Write  | Record a payment and apply it to an invoice                            | Yes                |
| `create_project`                 | Write  | Create a new project                                                   | No                 |
| `create_project_appointment`     | Write  | Create an appointment on a project                                     | No                 |
| `create_project_deadline`        | Write  | Create a deadline on a project                                         | No                 |
| `create_share_link`              | Write  | Create a document share link                                           | No                 |
| `create_task`                    | Write  | Create a new task                                                      | No                 |
| `create_team`                    | Write  | Create a new team                                                      | No                 |
| `create_webhook_subscription`    | Write  | Create a webhook subscription for a Filevine event                     | No                 |
| `delete_billing_item`            | Delete | Delete a billing item                                                  | Yes                |
| `delete_collection_item`         | Delete | Delete an item from a custom collection section                        | Yes                |
| `delete_document`                | Delete | Delete a document                                                      | Yes                |
| `delete_folder`                  | Delete | Delete a document folder                                               | Yes                |
| `delete_invoice`                 | Delete | Delete an invoice from a project                                       | Yes                |
| `delete_project_deadline`        | Delete | Delete a deadline from a project immediately                           | No                 |
| `delete_share_link`              | Delete | Delete a share link                                                    | Yes                |
| `delete_task`                    | Delete | Delete a task                                                          | Yes                |
| `delete_team`                    | Delete | Delete a team                                                          | Yes                |
| `delete_webhook_subscription`    | Delete | Delete a webhook subscription                                          | Yes                |
| `finalize_invoice`               | Write  | Finalize an invoice on a project                                       | Yes                |
| `get_billing_item`               | Read   | Get a specific billing item on a project                               | No                 |
| `get_collection_item`            | Read   | Get a single item from a custom collection section                     | No                 |
| `get_contact`                    | Read   | Get a contact by ID                                                    | No                 |
| `get_contact_addresses`          | Read   | Get one page of addresses for a contact                                | No                 |
| `get_contact_emails`             | Read   | Get one page of email addresses for a contact                          | No                 |
| `get_contact_phones`             | Read   | Get one page of phone numbers for a contact                            | No                 |
| `get_contact_projects`           | Read   | Get one page of projects associated with a contact                     | No                 |
| `get_countries`                  | Read   | Get the list of available countries for contact addresses              | No                 |
| `get_current_user`               | Read   | Get the currently authenticated user (me)                              | No                 |
| `get_document`                   | Read   | Get a document by ID                                                   | No                 |
| `get_document_download_locator`  | Read   | Get a sensitive, short-lived download locator for a document           | No                 |
| `get_document_series`            | Read   | Get a document series template by ID                                   | No                 |
| `get_folder`                     | Read   | Get a folder by ID                                                     | No                 |
| `get_invoice_pdf`                | Read   | Get a sensitive, short-lived PDF download URL for an invoice           | No                 |
| `get_note`                       | Read   | Get a note by ID                                                       | No                 |
| `get_note_comment`               | Read   | Get a specific comment on a note                                       | No                 |
| `get_org_billing_codes`          | Read   | Get available billing codes for the organisation                       | No                 |
| `get_org_billing_settings`       | Read   | Get the organisation's billing settings                                | No                 |
| `get_org_rate_schedules`         | Read   | Get rate schedules for the organisation                                | No                 |
| `get_payment_link`               | Read   | Get the sensitive online payment link for a project                    | No                 |
| `get_project`                    | Read   | Get a project by ID                                                    | No                 |
| `get_project_billing_codes`      | Read   | Get available billing codes for a project                              | No                 |
| `get_project_billing_settings`   | Read   | Get billing settings for a project                                     | No                 |
| `get_project_billing_vitals`     | Read   | Get billing vitals (summary) for a project                             | No                 |
| `get_project_contacts`           | Read   | Get one page of contacts associated with a project                     | No                 |
| `get_project_deadline`           | Read   | Get a specific deadline on a project                                   | No                 |
| `get_project_form`               | Read   | Get a custom form section on a project by selector name                | No                 |
| `get_project_fund_transactions`  | Read   | Get trust/retainer fund transaction history for a project              | No                 |
| `get_project_funds`              | Read   | Get trust/retainer fund balances for a project                         | No                 |
| `get_project_invoices`           | Read   | Get one page of invoices for a project                                 | No                 |
| `get_project_team`               | Read   | Get the team members assigned to a project                             | No                 |
| `get_project_team_member`        | Read   | Get a specific team member on a project                                | No                 |
| `get_project_transactions`       | Read   | Get one page of billing transactions for a project                     | No                 |
| `get_project_type`               | Read   | Get a specific project type by ID                                      | No                 |
| `get_project_vitals`             | Read   | Get the vitals (key fields) for a project                              | No                 |
| `get_report`                     | Read   | Get a specific report by ID                                            | No                 |
| `get_share_link`                 | Read   | Get a sensitive document share link                                    | No                 |
| `get_task`                       | Read   | Get a task by ID                                                       | No                 |
| `get_team`                       | Read   | Get a team by ID                                                       | No                 |
| `get_user`                       | Read   | Get a user by ID                                                       | No                 |
| `get_user_appointments`          | Read   | Get appointments for a user                                            | No                 |
| `get_user_project_access`        | Read   | Get the list of projects a user has access to                          | No                 |
| `get_user_recent_projects`       | Read   | Get recently accessed projects for a user                              | No                 |
| `get_user_tasks`                 | Read   | Get tasks assigned to a user                                           | No                 |
| `get_webhook_subscription`       | Read   | Get a specific webhook subscription                                    | No                 |
| `incomplete_task`                | Write  | Mark a completed task as incomplete                                    | No                 |
| `list_classifications`           | Read   | List document classification categories                                | No                 |
| `list_collection_items`          | Read   | List items in a custom collection section of a project                 | No                 |
| `list_contacts`                  | Read   | List one page of contacts                                              | No                 |
| `list_document_series`           | Read   | List one page of document series templates                             | No                 |
| `list_documents`                 | Read   | List one page of documents                                             | No                 |
| `list_folders`                   | Read   | List document folders newest first, optionally sorting by name         | No                 |
| `list_mailroom`                  | Read   | List one page of items in the mailroom                                 | No                 |
| `list_note_comments`             | Read   | List note comments, newest first by default                            | No                 |
| `list_notes`                     | Read   | List one page of notes across projects                                 | No                 |
| `list_project_appointments`      | Read   | List one page of appointments for a project                            | No                 |
| `list_project_deadlines`         | Read   | List one page of deadlines for a project                               | No                 |
| `list_project_emails`            | Read   | List emails associated with a project                                  | No                 |
| `list_project_notes`             | Read   | List one page of notes on a project                                    | No                 |
| `list_project_tasks`             | Read   | List one page of tasks on a specific project                           | No                 |
| `list_project_teams`             | Read   | List teams assigned to a project                                       | No                 |
| `list_project_types`             | Read   | List one page of project (matter) types configured in the organisation | No                 |
| `list_projects`                  | Read   | List one page of projects in the requested order                       | No                 |
| `list_recently_opened_documents` | Read   | List recently opened documents for the current user                    | No                 |
| `list_reports`                   | Read   | List one page of available reports                                     | No                 |
| `list_share_links`               | Read   | List one page of document share links                                  | No                 |
| `list_tasks`                     | Read   | List one page of tasks across projects                                 | No                 |
| `list_teams`                     | Read   | List teams in the organisation                                         | No                 |
| `list_users`                     | Read   | List one page of users in the organisation                             | No                 |
| `list_webhook_events`            | Read   | List available webhook event types                                     | No                 |
| `list_webhook_subscriptions`     | Read   | List active webhook subscriptions                                      | No                 |
| `lock_document`                  | Write  | Lock a document to prevent editing                                     | No                 |
| `mark_invoice_sent`              | Write  | Mark an invoice as sent                                                | No                 |
| `move_documents`                 | Write  | Move documents to a folder                                             | No                 |
| `pin_note`                       | Write  | Pin a note                                                             | No                 |
| `pin_note_to_project`            | Write  | Pin a note to a project                                                | No                 |
| `pin_task`                       | Write  | Pin a task                                                             | No                 |
| `remove_contact_from_project`    | Delete | Remove a contact from a project                                        | Yes                |
| `remove_project_team_member`     | Delete | Remove a team member from a project                                    | Yes                |
| `remove_tag_from_contacts`       | Delete | Remove a tag from all contacts that have it                            | Yes                |
| `remove_tag_from_documents`      | Delete | Remove a tag from all documents that have it                           | Yes                |
| `remove_tag_from_notes`          | Delete | Remove a tag from all notes that have it                               | Yes                |
| `search_documents`               | Read   | Search a project's documents by title or keyword                       | No                 |
| `set_project_rate_schedule`      | Write  | Set the rate schedule for a project                                    | No                 |
| `snooze_task`                    | Write  | Snooze a task until a future date (ISO 8601 format)                    | No                 |
| `unlock_document`                | Write  | Unlock a document to allow editing                                     | No                 |
| `unpin_note`                     | Write  | Unpin a note                                                           | No                 |
| `unpin_note_from_project`        | Write  | Unpin a note from a project                                            | No                 |
| `unpin_task`                     | Write  | Unpin a task                                                           | No                 |
| `update_billing_item`            | Write  | Update a billing item on a project                                     | Yes                |
| `update_collection_item`         | Write  | Update an item in a custom collection section                          | No                 |
| `update_contact`                 | Write  | Update a contact                                                       | No                 |
| `update_document`                | Write  | Update a document's metadata                                           | No                 |
| `update_folder`                  | Write  | Update a document folder                                               | No                 |
| `update_invoice`                 | Write  | Update an invoice on a project                                         | No                 |
| `update_note`                    | Write  | Update a note                                                          | No                 |
| `update_note_comment`            | Write  | Update a comment on a note                                             | No                 |
| `update_project`                 | Write  | Update a project                                                       | No                 |
| `update_project_contact`         | Write  | Update a contact's role or attributes on a project                     | No                 |
| `update_project_deadline`        | Write  | Update a deadline on a project                                         | No                 |
| `update_project_form`            | Write  | Update a custom form section on a project                              | No                 |
| `update_project_team_member`     | Write  | Update a team member's role on a project                               | No                 |
| `update_task`                    | Write  | Update a task                                                          | No                 |
| `update_webhook_subscription`    | Write  | Update a webhook subscription                                          | No                 |

<!-- tools:end -->

## Prompts

<!-- prompts:start -->

| Prompt             | Inputs       | Outcome                                                                                            |
| ------------------ | ------------ | -------------------------------------------------------------------------------------------------- |
| `daily_briefing`   | None         | Rank deadlines, overdue tasks and pending invoices, with gaps by project.                          |
| `intake_triage`    | `project_id` | Check team assignments, linked contacts, tasks, document matches and billing setup.                |
| `billing_workflow` | `project_id` | Review billing vitals and invoices, identify missing data and separate optional financial actions. |

<!-- prompts:end -->

## Resources

<!-- resources:start -->

| Resource                      | Source              | Contents                                                                                   |
| ----------------------------- | ------------------- | ------------------------------------------------------------------------------------------ |
| `filevine://capabilities`     | Local JSON          | Operation groups, effects, paging bounds, arguments and URIs.                              |
| `filevine://guide/workflows`  | Local Markdown      | ID lookups, filters, page controls and project workflows.                                  |
| `filevine://reference/safety` | Local Markdown      | Permissions, confirmation inputs, error handling and retry limits.                         |
| `filevine://security-notes`   | Local Markdown      | Compatibility alias for the safety reference.                                              |
| `filevine://project_types`    | Live JSON           | First page of up to 50 project types.                                                      |
| `filevine://classifications`  | Live JSON           | Document categories returned in one unpaged Filevine response.                             |
| `filevine://schema/{entity}`  | Local JSON template | Registered create and update schemas for an entity such as `project`, `contact` or `task`. |

<!-- resources:end -->

## Safety

**Check the target before making changes.** Filevine permissions and client approval settings control access. The existing `confirm` input guards against accidental execution. Of the 16 delete operations, 15 require `confirm=true`. **`delete_project_deadline` acts immediately** with the project and deadline IDs. `archive_project` requires confirmation and soft-deletes the project.

Six financial operations also require `confirm=true`. Other financial changes, including `create_invoice`, `update_invoice`, `mark_invoice_sent` and `set_project_rate_schedule`, take effect without that input. Omitting a required confirmation returns an error before sending the request. Check whether a payment or other change succeeded before repeating it.

### HTTP mode

Stdio is the default. Set `FILEVINE_MCP_TRANSPORT=streamable-http` to serve the stateless Streamable HTTP transport from MCP specification 2026-07-28 at `/mcp`. Each modern request stands alone without an initialization handshake or `Mcp-Session-Id`. Clients on earlier protocol versions are served on the same endpoint.

> **Warning — this endpoint has no authentication and no TLS.** Anyone who can reach the port can run every tool, including write and delete tools, with this server's vendor credentials. Keep the default loopback bind (`127.0.0.1`), or put the server behind an authenticating TLS proxy on a private network. `FILEVINE_MCP_ALLOWED_HOSTS` and `FILEVINE_MCP_ALLOWED_ORIGINS` protect against browser DNS rebinding. Direct callers can still reach the service. A proxy in front of it needs connection and idle timeouts because a legacy-style `GET /mcp` with `Accept: text/event-stream` holds a stream open until the client disconnects.

| Variable                       | Default     | Purpose                                                                                                                                                  |
| ------------------------------ | ----------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `FILEVINE_MCP_TRANSPORT`       | `stdio`     | `stdio` or `streamable-http`.                                                                                                                            |
| `FILEVINE_MCP_HOST`            | `127.0.0.1` | Bind address. `127.0.0.1`, `localhost` and `::1` use the SDK's built-in Host and Origin checks. Any other value requires `FILEVINE_MCP_ALLOWED_HOSTS`.   |
| `PORT`                         | `8080`      | Integer port.                                                                                                                                            |
| `FILEVINE_MCP_ALLOWED_HOSTS`   | unset       | Comma-separated `Host` header values accepted on a non-loopback bind, such as `mcp.example.com:8080` or `mcp.example.com:*`.                             |
| `FILEVINE_MCP_ALLOWED_ORIGINS` | unset       | Comma-separated `Origin` values accepted on a non-loopback bind, such as `https://client.example.com`. Requests without an `Origin` header are accepted. |

Filevine credentials come from the same configuration as stdio (see [Configuration](#configuration)), never from the request.

```bash
FILEVINE_MCP_TRANSPORT=streamable-http PORT=8080 uv run --locked filevine-mcp
```

Point the MCP client at `http://127.0.0.1:8080/mcp`. Responses use the SDK's default streaming mode, so a client that disconnects cancels its request.

### Error handling

Failed tool calls set `isError` and return a code, a safe explanation and a recovery step. Filevine response bodies, credentials, URLs and rejected values stay out of these errors.

| Code                | What to do                                                                                            |
| ------------------- | ----------------------------------------------------------------------------------------------------- |
| `AUTH_FAILED`       | Check your organization and region, then run setup again. A 401 triggers one token refresh and retry. |
| `PERMISSION_DENIED` | Ask your Filevine administrator to check the app scopes and project role.                             |
| `NOT_FOUND`         | Look up the record again and verify its project.                                                      |
| `VALIDATION_ERROR`  | Check the named field, required arguments and any confirmation input.                                 |
| `RATE_LIMITED`      | Wait for the reported delay before trying again.                                                      |
| `UPSTREAM_ERROR`    | Check Filevine service status and verify any attempted change.                                        |
| `TIMEOUT`           | Check connectivity and the outcome of a write before repeating it.                                    |
| `UNSUPPORTED`       | Check the actions available for this account in Filevine.                                             |

Filevine requests use a 30-second timeout. For HTTP 429, the server respects `Retry-After` (default 10 seconds). It stops if the next wait would exceed the remaining budget. It does not retry timeouts, connection failures or server errors automatically.

## Security and privacy

The server sends tool arguments to your configured Filevine region and returns results to your MCP client. Choose a client allowed to handle matter data. Protect document links and billing details. Diagnostics report operation names, failure categories and wait times. Report suspected security issues privately using [the security policy](SECURITY.md).

### Credential storage

By default credentials are stored in your operating system's native secret store
via the cross-platform [`keyring`](https://github.com/jaraco/keyring) library.

| OS      | Backend                                  |
| ------- | ---------------------------------------- |
| macOS   | Keychain                                 |
| Windows | Credential Manager                       |
| Linux   | Secret Service (GNOME Keyring / KWallet) |

Secrets saved to the keyring use the service name `filevine-mcp`.

The Filevine access token is cached separately in `~/.filevine-mcp/tokens.json` with `0600` permissions, whichever backend holds the credentials.

**File fallback.** On a host with no keyring backend (e.g. a headless Linux box
without Secret Service), or if you set `FILEVINE_MCP_USE_KEYRING=0`, credentials
fall back to a `~/.filevine-mcp/.env` file with `0600` permissions.

On Windows, the file is stored in the user's profile and protected by Windows'
default per-user access rules. On POSIX, files are created with `0600` permissions
and writes fail closed if private permissions cannot be established.

**Read order.** A credential already set in the process environment wins. Otherwise the server reads the OS keyring, then the `.env` file fallback. To make a secret rotated in the keyring take effect, unset `FILEVINE_CLIENT_ID` and `FILEVINE_CLIENT_SECRET` in the shell that starts the server.

### Authentication notes

Filevine authorizes with a personal access token (PAT) together with your client ID and client secret. The server posts them to your region's identity host (`/connect/token`) and receives an access token. No browser authorization is required. Access tokens are cached and requested again when they expire. Three regions are supported with separate API and identity hosts.

| Region | API Host            | Identity Host            |
| ------ | ------------------- | ------------------------ |
| us     | api.filevineapp.com | identity.filevine.com    |
| ca     | api.filevineapp.ca  | identity.filevine.ca     |
| cjis   | api.filevinegov.com | identity.filevinegov.com |

`FILEVINE_REGION` and setup accept only `us`, `ca`, or `cjis`. Values are trimmed and lowercased. Unknown values fail with an error.

### Webhook destination allowlist

Set `FILEVINE_ALLOWED_DESTINATION_HOSTS` in the server environment. One example is `FILEVINE_ALLOWED_DESTINATION_HOSTS=hooks.firm.example,.integrations.firm.example`. Comma-separated exact hosts allow only that host. A leading dot allows the domain and its subdomains. Matching ignores case and trailing dots and normalizes IDNA. An empty or unset list refuses destination URLs before any request. HTTPS, no userinfo, and public literal addresses remain required. This administrator-owned list prevents model-supplied destinations from sending data to arbitrary hosts, including private-address DNS aliases and unapproved redirectors. Approve only hosts whose DNS and redirects the firm trusts. The vendor executes requests later. Tools cannot change this setting.

Webhook destinations in `fields_json` use an explicit set of destination aliases, validated by the same allowlist even inside nested objects and arrays. Unrelated fields such as `securityLevel` and `jurisdiction` pass unchanged.

## Troubleshooting

| Symptom                           | Check                                                                                                            |
| --------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| Authorization fails               | Verify the region and organization ID. Refresh credentials with the setup command and run verification again.    |
| Server missing in the client      | Check the absolute clone path, make sure the client can launch `uv` and restart the client.                      |
| Rate limit reached                | Wait for the delay in the error and narrow the project scope before continuing.                                  |
| Unexpected token or invalid JSON  | Keep stdout for MCP messages. Run setup and verification separately in a terminal.                               |
| HTTP refuses to start             | Check the transport value, integer port and host allowlist. Start with loopback.                                 |
| A document search returns nothing | Verify the project, spelling and access rights. Try another specific term before concluding the file is missing. |

## Development

The tests use offline Filevine responses and require no account.

```bash
uv sync --locked
uv run --locked pytest -q
uv run --locked pytest -q tests/test_gold_standard_contract.py
uv run --locked python tests/spec_check.py
uvx ruff check .
```

See the [changelog](CHANGELOG.md) for client-visible changes.

## License

[MIT](LICENSE)

Built and maintained by [Rosen Advertising](https://rosenadvertising.com/).<br>
Ask about hosting with [DataLink](https://rosenadvertising.com/datalink/?utm_source=github&utm_medium=readme-footer&utm_campaign=filevine-mcp).

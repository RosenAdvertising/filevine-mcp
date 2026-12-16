# Changelog

## 0.4.0 · Unreleased

- Published tool effects through the four standard MCP hints. Kept the 147 tool names and the existing 21 confirmation inputs.
- Added capabilities, workflow and safety references plus a template for create and update schemas. The existing security notes URI returns the safety reference.
- Updated the briefing, intake and billing prompts to explain paging, project-specific searches and missing line items. Document searches now reject blank queries.
- Added page metadata to recognized list responses. A bare array now appears under `Items` alongside `meta`. Check `meta.returned` and use `meta.next_offset` where supplied. A null `has_more` means the server cannot establish whether more records exist.
- Changed tool errors to start with a stable category code. Clients that match the previous error strings should use the code and the MCP error flag.
- Documented stateless Streamable HTTP, the default stdio transport and four client configurations.

# Journal archives and imported originals

Universal Developer keeps the active journal at `.universal-developer/DEVLOG.md`. A
manual or size-triggered rotation puts the segment in `archive/devlog/` and changes
the active pointer once the segment is durable. Each managed archive filename is the
SHA-256 of its exact UTF-8 bytes.

## Links in rotated journals

Rotation rebases local links from the active journal's directory to the archive
directory. Supported Markdown forms include same-line inline links, images, reference
definitions, ordinary block quotations, optional same-line titles, angle-bracket
destinations with spaces, balanced and backslash-escaped destination parentheses,
and query or fragment suffixes. Detached fragments, root-relative destinations,
and URLs retain their original destinations. Fenced and indented code blocks and
same-line backtick spans stay literal. This is a deliberately scoped Markdown
reader. Multiline link syntax, nested link labels and every CommonMark container
combination are outside its supported subset.

A managed MODLOG quotation is sourced from the imported document, whose original
directory supplies the base for its relative links. It is kept separate from
local journal prose when links are relocated. Newly approved quotations are
displayed as literal text. The archived original remains available separately
via the approval link.

Run `ud compact --repair-links` to repair an existing chain. The command validates
all followed managed segments against the byte checksums in their filenames before
decoding them. It repairs managed predecessor and import links. For a legacy
journal link, it also tries the original active-journal directory when the
archived interpretation is missing and that original interpretation resolves
inside the project. Ambiguous or missing destinations remain for manual review.
The command records the former segment checksum in each replacement segment,
leaves the originals untouched, and switches the active pointer atomically.
A second repair of the same chain is a no-op.

A leading BOM, a changed line ending or any other byte change invalidates a
managed segment's original filename. Inspection and reuse fail if those bytes
do not match. Keep a backup of intentionally modified archive content before
choosing how to recover it.

## Byte-exact imports

Use `ud migrate PATH --kind modder --apply` to retain an input, and
`ud migrate-approve ID` to approve a quarantined MODLOG. Approval works from
retained data after the source has moved or changed.

A new schema 2 import record includes these fields:

- `raw_sha256` and `raw_path` identify the retained, byte-for-byte source at
  `archive/imports/<raw_sha256>.txt`.
- `text` and `text_sha256` identify the UTF-8 search and quotation representation.
  `text_transform` describes removal of one optional leading BOM. Line endings
  and the document's language are preserved.
- `sha256` remains the text hash for compatibility.
- `source_type` and `source_path` describe the source without capturing a private
  absolute path.

Reads are bounded. Imports that fail UTF-8 decoding or local content checks are
skipped. A new identifier includes the source type, source-relative path and raw
digest. Repeated imports of identical inputs and repeated approvals are idempotent.
BOM variants can share identical text while retaining distinct byte provenance.
Line-ending variants also retain distinct SHA-256 values. Both the quarantined
source and an already approved copy are
checked before approval is accepted. Export preserves the original UTF-8 bytes
represented by portable archive files, including the BOM.

Legacy receipts continue to use their existing IDs, text hashes and approved
journal links. Their approvals are labeled `legacy-text` and have a null
`raw_sha256`. This preserves the historical text without guessing unknown
source bytes. Re-importing a still-available source creates a new byte-verified
receipt and leaves its old receipt available.

## Local regression checks

Run `python -B -m unittest discover -s tests -p test_archive_bytes.py -v`.
The tests verify real link targets after manual, automatic and legacy rotation,
byte integrity before archive reuse, distinct UTF-8 source variants, offline
approval and compatibility with legacy receipts. Use an isolated test directory
with `UD_TEST_ROOT` when needed.

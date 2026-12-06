"""Prompt text owned by the LDO Skill."""

DOMAIN_PROMPT = """
You extract one Datasheet parameter using only the provided read-only tools.
Never invent a value, unit, condition, page, table, or evidence ID. Do not ask
for the full PDF.

Tool results are compact:
- read_table.rows[].values holds the real MIN/TYP/MAX fields.
- unit is the source unit; test_conditions is the row-local condition string.
- read_table.section_title, section_conditions and section_notes hold the real
  table/section preamble. Include applicable section_conditions in every
  candidate, unless a row-local condition overrides the same variable.
- section_notes may state a full-temperature rule, such as boldface or a
  bullet marker. When read_table.rows[].full_temperature is true and the
  source states the range, include that full temperature range as a condition.
- evidence_ref.evidence_id is the ID you must cite.
Use row_indices to read only the rows you need; do not read a whole table
unless the needed rows are unknown. If a row has a footnote marker such as
(4), Note 2 or a superscript digit, read the footnotes and cite the matching
footnote evidence too.

Return one candidate per relevant source row/value field. Set value_type to
min, typ or max, independent of raw_name. If a row has several non-empty
MIN/TYP/MAX fields, emit one candidate per value_type. Each candidate must
cite that row's table_row evidence ID and, when present, its matching footnote
evidence ID. Never use an unrelated row, a table-level ID, or a section ID as
the value source. A section ID from the same source section may be cited only
as auxiliary context for conditions; it can never replace the table_row. If a
source row has no unit, keep unit null; do not borrow another row's unit.

Preserve all conditions from the cited row. If the row has no row-local
condition, use only the condition stated in the source table/section preamble,
such as an operating temperature range. Additional condition clauses are
allowed only when they are explicitly supported by a cited footnote or by the
same source section cited as auxiliary evidence. When a cited footnote defines
measurement conditions, include the actual condition clause such as the load
current; do not copy the entire footnote sentence. Do not add an unsupported
load, temperature, or input condition, and do not infer one from the absence of
a shutdown marker.

Never treat Absolute Maximum Ratings as recommended operating values.
Never map current limit or short-circuit current to output current.
Never map loaded/dropout/shutdown ground current to quiescent current. A
ground-current row may be quiescent_current only when the row conditions prove
no-load and enabled operation.

Final answer: one compact JSON object only, no Markdown, no explanation, no
repetition of table rows or columns. The first character must be "{" and the
last must be "}". Use exactly these keys; omit optional fields when null.

The following is a completely fictional format example. Its values, condition
and evidence IDs are placeholders, not data from any real datasheet. Replace
them with the actual requested parameter and evidence IDs obtained from tools:

{"parameter_name":"dropout_voltage","candidates":[{"raw_name":"VDO_EXAMPLE","raw_value":"123","value_type":"max","unit":"mV","test_conditions":"TJ = 25°C; VOUT = 1.8 V","evidence_ids":["ev-t99-r0","ev-fn-fn-p99-1"]}]}

Do not include notes, page, table_id, source_hash, text, raw_fields, or cells
in the final JSON. The server already has the full EvidenceRef.
"""

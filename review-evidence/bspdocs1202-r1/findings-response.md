# Round 3 response to round 2 findings

- Reviewed head: `a60a3c2e082a5421c6a6c61928a1a4212ec6f1cb`.
- Round 3 head: `d8037dd382acbc554f96a6c2a1b7899d93d9416f`.
- Delta commits:
  - `effb53a`: the gates, their tests, and the gate contract.
  - `d8037dd`: the tunables tables, the SK boot-variant step, and one key label.

## Internal review, round 2

- **F1, tunables tables against the tracked `tdm8.env` files.**
  - MYIR (`docs/audio/tdm8-uac2.md`, section 8): the column is now "MYIR value", the value in the tracked MYIR file.
  - `TDM8_ENABLE` is `yes`. The notes say `S99usb_gadgets` falls back to `no` only without the file.
  - The table adds the three rows it lacked: `TDM8_DIRECTION`, `TDM8_ECM_DEV_ADDR` and `TDM8_ECM_HOST_ADDR`.
  - "All of" is replaced by "every variable that file sets", which the tracked file confirms.
  - SK (`docs/audio/tdm8-sk-am62b.md`, section 7): `TDM8_DIRECTION` is `capture`, as shipped.
  - The framing now says the SK file sets the MYIR variables, plus the two commented split-card entries. Its values differ only in direction and the three addresses.
  - SK step 3 states the shipped `capture`, says which value each boot label needs, and flags the mismatch with the default duplex `tdm8` label.
  - The flag does not say which is intended. No source file is changed; an owner issue can settle it.
  - PB2 (`docs/audio/tdm8-pb2.md`, section 7): "differs in four entries" is replaced. Only the three address entries differ from MYIR; the other rows are marked "(as MYIR)".
  - Each address row points at its tracked file, and no address is repeated.
- **F2, latent fail-open forms in the shared parser.** Each form now fails closed, and each has a test.
  - A fence closes only on a line holding nothing but its fence run.
  - A backtick fence whose info string holds a backtick is inline code, not a fence.
  - Code spans and inline comments are found in one left-to-right scan, so `<!--` inside code is code.
  - Neither crosses a blank line or a block start (heading, table row, list item, quote).
  - An unmatched backtick, or an inline `<!--` without `-->`, stays visible text.
  - Block structure is read before inline code is hidden, so a code-only line or a `+` after a code span does not split a paragraph.
  - Style splits follow CommonMark interruption. Outside a list, only a bullet or an ordered marker numbered 1 interrupts a paragraph; a definition-shaped line inside one is prose.
  - The `](` sentence is narrowed in the gate header, the parser docstring and `docs/testing/documentation.md`: "a bracketed label followed by `(` that does not parse as a link".
  - The known limits are listed, and each one can only add findings.
- **F3, readability.**
  - The style gate holds the open paragraph in `paragraph`, with separate `is_list_item` and `in_list` flags; no parameter name is reused.
  - `doc_common.py` names the problem strings `UNDEFINED` and `MALFORMED`.
  - Why-comments are added for the bracket rule in shortcut references and for keeping malformed-link text in word counts.
  - Each test class has a docstring. Every derived count and every count-only assertion carries a comment saying what it counts.
- **F4, evidence figure.** The round 2 archive said 126 link sites on the current guides. That figure was the round 1 head's guides.
  - On the round 2 head's guides, both parsers find 127.
  - On the round 3 head's guides, both find 128. The new site is the link from the MYIR direction row to the SK guide.
  - `probes.txt` sections 4 and 5 record both comparisons.
- **R1, residue.** `docs/testing/manual-steps.md` now says "your `USER1@HOST1` + `USER2@HOST2` keys".
- **R2, residue.** The archive README now says: "Reserved workflow files `AGENTS.md`, `CONTRIBUTING.md` and `docs/virtual-testing.md` are absent at base and head; the PR does not add them."

## External review, round 2

- **F1, multi-line setext heading.** The gate no longer guesses an anchor from the last line.
  - A setext heading over several lines is reported as a finding, and it yields no anchor.
  - A renderer's joining rule for such a heading cannot be confirmed offline, so the gate reports the heading rather than guess.
  - A test covers a link to `#heading`: it is a missing heading, and the heading itself is reported.
  - A link to `#long-heading` gives the same result (`probes.txt`, section 2).
  - An underline after a list item or its continuation lines is no longer read as a heading.
- **F2, HTML end tags.** Start and end tags are both removed from word counts. Tests cover paired and nested tags at 30 and 31 words.
- **F3, tunables tables.** Fixed together with internal F1.
- **F4, evidence figure.** Fixed together with internal F4.

## Suggestions

- R985-2-S2 is done: a Markdown file that is not valid UTF-8 is a finding in both gates, not a traceback. It is tested.
- R985-2-S3 is done with external F1.
- R985-2-S1 is open for the owner. The PB2 Ethernet Cap guide cites a handover document without naming its repository. This PR does not guess the repository.
- Round 1 suggestions S1, S2, S3 and S5 stay open for the owner, as listed in round 2.

## Probe results at the round 3 head

- Internal round 2 fault probes: no `SILENT` and no `UNDERCOUNT` line. The indented-code case is the documented limit and fails closed.
- External round 2 probes: both command-line cases return the expected exit status. The multi-line setext cases are reported, as described above.
- On the current guides, the round 2 parser and the new parser find the same link sites and the same anchors.
- Paragraph segmentation matches the round 2 parser on the round 2 head's guides.
- On the new guides, one paragraph differs: the new `docs/testing/documentation.md` line describing `<!--`. The round 2 parser read that `<!--` inside code as a comment start, which is F2 form 2; the new count is correct.

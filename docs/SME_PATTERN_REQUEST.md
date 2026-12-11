# Request to SMEs: describe the messy page patterns you see

We can only build test pages from **synthetic** content, so we need written descriptions of what real pages
look like. Please **don't copy real text, names, hostnames or data.** Describe each pattern in your own words,
with made-up examples.

For each of the 5–10 most common patterns, please describe:

1. **Name:** e.g. "Runbook written as one long paragraph", "Troubleshooting buried in a Q&A thread".
2. **How common:** rough share of pages in your spaces (e.g. 1 in 5).
3. **Page type:** How-To, Troubleshooting, meeting notes, status, other.
4. **Structure:** headings or none, numbered lists, tables for steps, screenshots-only steps,
   steps inside expand sections, content in attached files, mixed meeting notes and procedures.
5. **Macros used:** e.g. expand, panels, Jira links, page includes, excerpt-include, status, code blocks.
6. **What makes it hard:** e.g. the error message is only in a screenshot, rollback steps live on another page, there are versions for several environments on one page.
7. **A made-up mini example** (3–10 lines) that has the same *shape*.

Also useful:
- Title conventions for meeting notes and status pages in your spaces (e.g. "YYYY-MM-DD Weekly Sync").
- Labels your teams already use (e.g. `meeting-notes`, `kb-howto`, `decision`).
- Pages that *look* like meeting notes but are authoritative (or the reverse).

The AI Lab will turn each pattern into synthetic pages (`synthetic_corpus/_build_corpus.py`) with golden outputs,
and re-run the evaluation.

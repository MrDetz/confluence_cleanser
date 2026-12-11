# Phase 0: checks to run on the real systems

These items were built against documented APIs and a fake Confluence, and **could not be tested against your
Confluence 10.2.20 or your LiteLLM/vLLM deployment.** Check each one on a **test space** before the pilot.

## Confluence Data Center 10.2.20

| # | Check | How | If it fails |
|---|---|---|---|
| C1 | Service account PAT works and sees the target spaces | `cleanser check` | Fix permissions (needs view, add page, edit, add attachment, labels in each space) |
| C2 | **Edit restrictions on archive pages** | Approve one page in a test space; check the archive copy's restrictions | `set_edit_restriction` tries 3 endpoint variants. If none works the run report says so. Set `archive.restrict_edit: false` and restrict the *AI Archive* tree by hand, or tell us which endpoint DC 10.2 needs |
| C3 | Storage format round trip | Plan a page, then `propose`; compare the `[PROPOSED]` page with `proposed.md` | Report any macro that renders badly |
| C4 | Edit detection after Confluence normalises storage | Propose, then approve **without** editing; the ledger review should show `edited=0` | If Confluence rewrites storage on save, edits may be over-counted. A tolerance can be added |
| C5 | @mention notifications from pages the service account creates | Check that the reviewer got a notification | If not, send reviewers the `cleanser reviews` list |
| C6 | Active-user detection | Set `owners.use_admin_active_users_api: true` (admin rights) **or** `owners.active_users_file` (LDAP export). Without either, deactivated users can't be told apart from active ones | Use the LDAP export file |
| C7 | Attachment upload size limit and the `X-Atlassian-Token: nocheck` header | Archive a page with a large attachment | Raise the limit or exclude very large pages |
| C8 | Pages with view restrictions | Include one in a test selection | The service account must be able to see them, or they will error in plan |
| C9 | Deleting a `[PROPOSED]` page puts it in the space trash | Approve, then check the space trash | Space admins can purge the trash on a schedule |

## LiteLLM → vLLM → Gemma 4 31B

| # | Check | How | If it fails |
|---|---|---|---|
| L1 | `response_format: json_schema` is passed to vLLM (guided decoding) | `cleanser check`; then `eval` and check `first_try_valid_rate` in metrics | Set `llm.use_json_schema: false` (falls back to json_object + schema in the prompt) |
| L2 | Thinking mode | If replies are slow or contain reasoning text, try `llm.extra_body: {chat_template_kwargs: {enable_thinking: false}}` | Check the Gemma 4 chat template that vLLM uses |
| L3 | Vision through LiteLLM | `cleanser check` → `llm_vision.ok` | Set `llm.vision_model` to the LiteLLM alias that accepts images, or `images.enabled: false` |
| L4 | Context and throughput on 2× L40 | Run `eval`; check p95 latency and tokens | Lower `llm.max_input_tokens` (long pages go to a person) or raise vLLM `max_model_len` |
| L5 | `metadata` field accepted | `check` succeeds | If LiteLLM rejects it, remove it in `llm/client.py` |
| L6 | Timeouts | Large pages under load | Raise `llm.timeout_s` |

## Model quality gate (recommended before the pilot)

```
cleanser eval --corpus /app/synthetic_corpus --llm-only
cleanser corpus-snapshot --name pilot-gold --space <SPACE> --limit 60   # SMEs fill expected_type
cleanser eval --corpus /data/corpus/pilot-gold
```
Suggested gate: exclude precision ≥ 0.95 (very few authoritative pages hidden by mistake), type accuracy ≥ 0.85,
fidelity pass+warn ≥ 0.80 on How-To/Troubleshooting pages, and zero invented commands or URLs in approved pages.

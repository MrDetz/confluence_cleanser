from confluence_cleanser.content import storage as st
from confluence_cleanser.content.extract import extract, to_markdown
from confluence_cleanser.content.fidelity import check
from confluence_cleanser.content.render import Renderer

BODY = (
    '<ac:structured-macro ac:name="details"><ac:rich-text-body><table><tbody>'
    '<tr><th>Owner</th><td><ac:link><ri:user ri:username="jdoe"/></ac:link></td></tr>'
    '<tr><th>Team</th><td>Payments</td></tr></tbody></table></ac:rich-text-body></ac:structured-macro>'
    "<h1>Reset&nbsp;the cache</h1>"
    "<p>Open the <strong>Admin</strong> console and run <code>cache flush --all</code> on node 3 of 12. "
    'See <ac:link><ri:page ri:content-title="Cache FAQ"/></ac:link>.</p>'
    '<p><ac:image ac:alt="console"><ri:attachment ri:filename="console.png"/></ac:image></p>'
    '<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">bash</ac:parameter>'
    "<ac:plain-text-body><![CDATA[redis-cli -p 6380 FLUSHALL && echo '<done>']]></ac:plain-text-body></ac:structured-macro>"
    "<table><tbody><tr><th>Node</th><th>Port</th></tr><tr><td>cache-01</td><td>6380</td></tr></tbody></table>"
    '<p>Tracked in <ac:structured-macro ac:name="jira"><ac:parameter ac:name="key">OPS-77</ac:parameter></ac:structured-macro>.</p>'
)


def test_extract_freezes_non_text_elements_and_reads_properties():
    ex = extract(BODY)
    kinds = sorted(f.kind for f in ex.frozen.values())
    assert kinds == ["CODE", "IMG", "JIRA", "LINK", "TABLE"]
    assert "⟦CODE-1⟧" in ex.text and "redis-cli" not in ex.text  # model never sees code as editable text
    assert ex.property("Owner").value_text == "@jdoe"
    assert ex.property("Team").value_text == "Payments"
    assert "Reset the cache" in ex.headings[0]


def test_cdata_and_special_characters_survive_round_trip():
    ex = extract(BODY)
    r = Renderer(ex)
    xml = r.paragraph("Run this: ⟦CODE-1⟧ then check ⟦TABLE-1⟧")
    assert "<![CDATA[redis-cli -p 6380 FLUSHALL && echo '<done>']]>" in xml
    assert st.is_well_formed(xml)


def test_inline_tokens_restored_inside_paragraph():
    ex = extract(BODY)
    r = Renderer(ex)
    xml = r.paragraph("See ⟦LINK-1⟧ and ⟦JIRA-1⟧ for details.")
    assert xml.startswith("<p>") and 'ri:content-title="Cache FAQ"' in xml and "OPS-77" in xml
    assert st.is_well_formed(xml)


def test_block_token_split_out_of_paragraph():
    ex = extract(BODY)
    xml = Renderer(ex).paragraph("Before ⟦IMG-1⟧ after")
    assert xml.startswith("<p>Before</p><ac:image") and xml.endswith("<p>after</p>")


def test_markdown_export_has_no_tokens():
    md = to_markdown(extract(BODY))
    assert "⟦" not in md
    assert "```bash" in md and "| Node | Port |" in md and "[[Cache FAQ]]" in md


def _good_strings():
    return ["Open the **Admin** console.", "Run `cache flush --all` on node 3 of 12.", "⟦IMG-1⟧ ⟦CODE-1⟧ ⟦TABLE-1⟧",
            "See ⟦LINK-1⟧.", "Tracked in ⟦JIRA-1⟧.", "Reset the cache."]


def test_fidelity_passes_faithful_output():
    rep = check(extract(BODY), _good_strings())
    assert rep.status in ("pass", "warn"), rep.failures


def test_fidelity_fails_dropped_token():
    s = [x.replace("⟦TABLE-1⟧", "") for x in _good_strings()]
    rep = check(extract(BODY), s)
    assert rep.status == "fail" and "⟦TABLE-1⟧" in rep.missing_tokens


def test_fidelity_fails_invented_token_and_duplicate():
    rep = check(extract(BODY), _good_strings() + ["⟦CODE-9⟧", "⟦IMG-1⟧"])
    assert rep.status == "fail" and "⟦CODE-9⟧" in rep.unknown_tokens and "⟦IMG-1⟧" in rep.duplicate_tokens


def test_fidelity_fails_invented_command_url_and_number():
    rep = check(extract(BODY), _good_strings() + ["Then run `rm -rf /var/cache`.", "See https://evil.example.com/x", "Use port 8443."])
    assert rep.status == "fail"
    assert rep.invented_code == ["rm -rf /var/cache"]
    assert rep.invented_urls == ["https://evil.example.com/x"]
    assert "8443" in rep.invented_numbers


def test_fidelity_requires_verbatim_error_messages():
    rep = check(extract(BODY), _good_strings(), verbatim=["Cache flush failed: permission denied"])
    assert rep.status == "fail" and rep.non_verbatim


def test_content_hash_ignores_inter_tag_whitespace():
    assert st.content_hash("<p>a</p>\n  <p>b</p>") == st.content_hash("<p>a</p><p>b</p>")
    assert st.content_hash("<p>a</p>") != st.content_hash("<p>b</p>")

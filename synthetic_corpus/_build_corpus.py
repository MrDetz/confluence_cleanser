"""Builds the synthetic corpus: fake but realistic, deliberately messy Confluence pages.

Contains NO real company data. Extend it with the SME "messy page patterns" (docs/SME_PATTERN_REQUEST.md):
add an entry to PAGES, run `python synthetic_corpus/_build_corpus.py`, and commit the result.

Each page folder: page.xml (storage format), meta.yaml (expected labels for evaluation),
golden.json (reference output for How-To / Troubleshooting pages), attachments/ (images).
"""
from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import yaml

ROOT = Path(__file__).parent


def png(seed: int, w: int = 64, h: int = 40) -> bytes:
    rows = []
    for y in range(h):
        row = b"\x00" + b"".join(bytes(((x * seed) % 256, (y * 7 + seed) % 256, (x + y + seed * 13) % 256)) for x in range(w))
        rows.append(row)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))


def step(action, details="", expected=""):
    return {"action": action, "details": details, "expected_result": expected}


PAGES = [
    # ------------------------------------------------------------------ OPS space
    dict(space="OPS", slug="ops-home", id=100001, title="Operations Home", parent=None, expected_type="reference",
         expected_domain="OPERATIONAL_RUNBOOKS_AND_PLAYBOOKS", creator="mchen",
         body='<p>Welcome to the Operations space. Runbooks, on-call information and team contacts live here.</p>'
              '<ac:structured-macro ac:name="children" ac:schema-version="2"><ac:parameter ac:name="all">true</ac:parameter></ac:structured-macro>'),
    dict(space="OPS", slug="runbooks", id=100002, title="Runbooks", parent="ops-home", expected_type="reference",
         expected_domain="OPERATIONAL_RUNBOOKS_AND_PLAYBOOKS", creator="mchen",
         body='<p>Index of operational runbooks.</p><ac:structured-macro ac:name="children" ac:schema-version="2" />'),
    dict(space="OPS", slug="vpn-setup", id=100010, title="Setting up the corporate VPN on a new laptop", parent="runbooks",
         expected_type="howto", expected_domain="OPERATIONAL_RUNBOOKS_AND_PLAYBOOKS", creator="jdoe", labels=["vpn", "laptop"],
         images=["vpn-client-settings.png", "vpn-connected.png"],
         body='<p><span style="color: rgb(0,0,0);">This page explains how to get the VPN working on a new laptop. I wrote this after setting up mine last month, hopefully it helps.&nbsp;</span></p>'
              '<p>You need to have your laptop enrolled in Intune first and you must be in the <strong>VPN-Users</strong> AD group, ask the Service Desk if you are not. Ping <ac:link><ri:user ri:username="mchen"/></ac:link> if stuck.</p>'
              '<h3>Steps</h3>'
              '<p>First download the GlobalConnect client from the Software Center and install it, then reboot. After the reboot open GlobalConnect and go to Settings and put in the portal address <code>vpn.corp.example.internal</code> and click Save.</p>'
              '<p><ac:image ac:alt="GlobalConnect settings screen"><ri:attachment ri:filename="vpn-client-settings.png"/></ac:image></p>'
              '<p>Then click Connect and sign in with your normal network password and approve the MFA push on your phone.<br/>If it asks for a certificate pick the one that starts with CORP-.</p>'
              '<p>When it works the icon turns green and you see Connected:</p>'
              '<p><ac:image><ri:attachment ri:filename="vpn-connected.png"/></ac:image></p>'
              '<p>To check from a terminal you can run:</p>'
              '<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">powershell</ac:parameter><ac:plain-text-body><![CDATA[Test-NetConnection intranet.corp.example.internal -Port 443]]></ac:plain-text-body></ac:structured-macro>'
              "<p>NOTE: don't install the old Cisco client at the same time, they conflict and break networking.</p>"
              '<p>If you need to remove it go to Settings &gt; Apps, uninstall GlobalConnect and reboot.</p>'
              '<p>See also <ac:link><ri:page ri:content-title="VPN troubleshooting FAQ"/></ac:link>.</p><p>&nbsp;</p>',
         golden=dict(
             summary="Install and set up the GlobalConnect VPN client on a new laptop.",
             product_system="GlobalConnect VPN", applies_to="New laptops enrolled in Intune",
             prerequisites=["Your laptop is enrolled in Intune.",
                            "You are in the **VPN-Users** AD group. Ask the Service Desk if you are not. If stuck, ping ⟦LINK-1⟧."],
             warnings=["Do not install the old Cisco client at the same time. They conflict and break networking."],
             steps=[step("Download the GlobalConnect client from the Software Center and install it."),
                    step("Reboot the laptop."),
                    step("Open GlobalConnect and go to **Settings**."),
                    step("Put in the portal address `vpn.corp.example.internal` and click **Save**.", "⟦IMG-1⟧"),
                    step("Click **Connect** and sign in with your normal network password."),
                    step("Approve the MFA push on your phone.", "If it asks for a certificate, pick the one that starts with CORP-.\n\n⟦IMG-2⟧",
                         "The icon turns green and you see **Connected**.")],
             verification=["To check from a terminal, run: ⟦CODE-1⟧"],
             rollback=["Go to **Settings > Apps**, uninstall GlobalConnect and reboot."],
             related=["⟦LINK-2⟧"], unplaced=["I wrote this after setting up mine last month, hopefully it helps."])),
    dict(space="OPS", slug="db-restore", id=100011, title="Postgres nightly backup restore procedure", parent="runbooks",
         expected_type="howto", expected_domain="OPERATIONAL_RUNBOOKS_AND_PLAYBOOKS", creator="mchen", labels=["postgres", "dba"],
         body='<h1>Postgres backup restore</h1><p>Owner: DBA team. Last tested on PostgreSQL 15.4.</p>'
              '<p>Backups run nightly at 01:00 via pgBackRest on the backup host. Use this procedure when you need to restore the reporting database to a point in time, e.g. after bad data load (see <ac:structured-macro ac:name="jira"><ac:parameter ac:name="key">DBA-482</ac:parameter></ac:structured-macro>).</p>'
              '<p><strong>Servers</strong></p>'
              '<table><tbody><tr><th>Role</th><th>Host</th><th>Port</th></tr><tr><td>Primary</td><td>pgrpt-01.corp.example.internal</td><td>5432</td></tr><tr><td>Backup host</td><td>pgbkp-01.corp.example.internal</td><td>22</td></tr></tbody></table>'
              '<ol><li>Open a change ticket and get approval from the DBA on call. Restores take the reporting DB offline for 30-60 minutes!</li>'
              '<li>ssh to the backup host and check the backup list<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">bash</ac:parameter><ac:plain-text-body><![CDATA[sudo -u postgres pgbackrest --stanza=reporting info]]></ac:plain-text-body></ac:structured-macro></li>'
              '<li>stop postgres on the primary (<code>sudo systemctl stop postgresql-15</code>) then run the restore with the target time:<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">bash</ac:parameter><ac:plain-text-body><![CDATA[sudo -u postgres pgbackrest --stanza=reporting --delta --type=time --target="2026-11-02 23:00:00" restore]]></ac:plain-text-body></ac:structured-macro></li>'
              '<li>Start postgres again <code>sudo systemctl start postgresql-15</code> and watch the log until it says database system is ready to accept connections.</li></ol>'
              '<p>afterwards run a count on the fact table and compare against the number in the load report. If it looks wrong you can restore again to an earlier time, the delta restore is fast.</p>',
         golden=dict(
             summary="Restore the reporting database to a point in time from the nightly pgBackRest backups, for example after a bad data load.",
             product_system="PostgreSQL reporting database (pgBackRest)", applies_to="PostgreSQL 15.4",
             prerequisites=["Open a change ticket and get approval from the DBA on call.", "The servers involved: ⟦TABLE-1⟧"],
             warnings=["Restores take the reporting DB offline for 30-60 minutes."],
             steps=[step("SSH to the backup host and check the backup list.", "⟦CODE-1⟧"),
                    step("Stop postgres on the primary.", "`sudo systemctl stop postgresql-15`"),
                    step("Run the restore with the target time.", "⟦CODE-2⟧"),
                    step("Start postgres again.", "`sudo systemctl start postgresql-15`",
                         "The log says database system is ready to accept connections.")],
             verification=["Run a count on the fact table and compare it against the number in the load report."],
             rollback=["If it looks wrong, restore again to an earlier time. The delta restore is fast."],
             related=["⟦JIRA-1⟧"],
             unplaced=["Owner: DBA team. Last tested on PostgreSQL 15.4.", "Backups run nightly at 01:00 via pgBackRest on the backup host."])),
    dict(space="OPS", slug="access-request", id=100012, title="How to request access to the data warehouse", parent="runbooks",
         expected_type="howto", expected_domain="OPERATIONAL_RUNBOOKS_AND_PLAYBOOKS", creator="rgupta", creator_active=False,
         labels=["kb-howto", "snowflake"],
         body='<ac:structured-macro ac:name="details" ac:schema-version="1"><ac:rich-text-body><table><tbody>'
              '<tr><th>Owner</th><td><ac:link><ri:user ri:username="rgupta"/></ac:link></td></tr><tr><th>Audience</th><td>Analysts</td></tr>'
              '</tbody></table></ac:rich-text-body></ac:structured-macro>'
              '<h2>Purpose</h2><p>Use this to get read access to the Snowflake data warehouse (ANALYTICS_PROD).</p>'
              '<h2>Steps</h2><ol><li>Go to the IT Service Portal and search for &quot;Data warehouse access&quot;.</li>'
              '<li>Fill in the form. Choose role <strong>ANALYST_RO</strong> unless your manager approved write access.</li>'
              '<li>Your manager approves the request.</li>'
              '<li>Within 1 business day you get an email with your username. Log in at the Snowflake web UI with SSO.</li></ol>'
              '<p>Related: <a href="https://wiki.corp.example.internal/display/DATA/Data+Classification">Data classification policy</a></p>',
         golden=dict(
             summary="Get read access to the Snowflake data warehouse (ANALYTICS_PROD).",
             product_system="Snowflake data warehouse (ANALYTICS_PROD)", applies_to="", prerequisites=[], warnings=[],
             steps=[step('Go to the IT Service Portal and search for "Data warehouse access".'),
                    step("Fill in the form. Choose role **ANALYST_RO** unless your manager approved write access."),
                    step("Your manager approves the request."),
                    step("Log in at the Snowflake web UI with SSO.", "Within 1 business day you get an email with your username.")],
             verification=[], rollback=[],
             related=["[Data classification policy](https://wiki.corp.example.internal/display/DATA/Data+Classification)"], unplaced=[])),
    dict(space="OPS", slug="release-meeting", id=100013, title="Release 4.2 deployment sync - 2026-11-03", parent="runbooks",
         expected_type="meeting_notes", expected_domain="UNKNOWN", creator="mchen",
         body='<p><strong>Date:</strong> 2026-11-03<br/><strong>Attendees:</strong> <ac:link><ri:user ri:username="mchen"/></ac:link>, <ac:link><ri:user ri:username="jdoe"/></ac:link>, A. Okafor</p>'
              '<h2>Discussion</h2><p>We walked through the 4.2 deployment. Plan is: 1. freeze merges Tuesday, 2. deploy to UAT Wednesday, 3. prod Thursday 20:00. Jamal thinks we should skip UAT for the hotfix, not agreed.</p>'
              '<h2>Action items</h2><ac:task-list><ac:task><ac:task-id>1</ac:task-id><ac:task-status>incomplete</ac:task-status><ac:task-body>Mei to update the runbook</ac:task-body></ac:task>'
              '<ac:task><ac:task-id>2</ac:task-id><ac:task-status>complete</ac:task-status><ac:task-body>John to book the change window</ac:task-body></ac:task></ac:task-list>'),
    # ------------------------------------------------------------------ PROD space
    dict(space="PROD", slug="prod-home", id=200001, title="Product Support Home", parent=None, expected_type="reference",
         expected_domain="DOMAIN_AND_PRODUCT_KNOWLEDGE", creator="aokafor",
         body="<p>Support knowledge for the customer portal, data products and APIs.</p>"),
    dict(space="PROD", slug="known-issues", id=200002, title="Known issues", parent="prod-home", expected_type="reference",
         expected_domain="DOMAIN_AND_PRODUCT_KNOWLEDGE", creator="aokafor",
         body='<p>Troubleshooting articles for known issues.</p><ac:structured-macro ac:name="children" ac:schema-version="2" />'),
    dict(space="PROD", slug="etl-failure", id=200010, title="Nightly ETL job fails with ORA-01555", parent="known-issues",
         expected_type="troubleshooting", expected_domain="DOMAIN_AND_PRODUCT_KNOWLEDGE", creator="jdoe", labels=["etl"],
         body="<p>Seen a few times in Q3. The nightly ETL (Informatica workflow wf_load_sales_fact) fails around 03:00 and the sales dashboards show yesterday&rsquo;s data.</p>"
              "<p>Error in the session log:</p>"
              '<ac:structured-macro ac:name="code"><ac:plain-text-body><![CDATA[ORA-01555: snapshot too old: rollback segment number 12 with name "_SYSSMU12$" too small]]></ac:plain-text-body></ac:structured-macro>'
              "<p>Root cause is the long running extract query overlapping with the DBA index rebuild job on the source system, undo retention gets exceeded.</p>"
              "<p>Fix: wait until the index rebuild finished (check with the DBA team in #dba-oncall), then restart the workflow from the Workflow Monitor: right click wf_load_sales_fact &gt; Restart. It takes about 40 min. Refresh the dashboards after.</p>"
              '<p>Long term fix tracked in <ac:structured-macro ac:name="jira"><ac:parameter ac:name="key">DATA-1193</ac:parameter></ac:structured-macro> (move the rebuild to Sunday).</p>'
              "<p>If it fails a second time raise a P3 with the Data Platform team.</p>",
         golden=dict(
             summary="The nightly ETL workflow wf_load_sales_fact fails with ORA-01555 when the extract query overlaps the DBA index rebuild job. Wait for the rebuild to finish, then restart the workflow.",
             product_system="Informatica workflow wf_load_sales_fact (nightly ETL)", applies_to="",
             symptoms=["The nightly ETL fails around 03:00.", "The sales dashboards show yesterday’s data."],
             error_messages=["⟦CODE-1⟧"],
             cause="The long running extract query overlaps with the DBA index rebuild job on the source system, and undo retention gets exceeded.",
             resolution_steps=[step("Wait until the index rebuild has finished.", "Check with the DBA team in #dba-oncall."),
                               step("Restart the workflow from the Workflow Monitor: right click wf_load_sales_fact > **Restart**.", "It takes about 40 min."),
                               step("Refresh the dashboards.")],
             workaround=[], escalation="If it fails a second time, raise a P3 with the Data Platform team.",
             related=["Long term fix tracked in ⟦JIRA-1⟧ (move the rebuild to Sunday)."], unplaced=["Seen a few times in Q3."])),
    dict(space="PROD", slug="sso-loop", id=200011, title="SSO login loop in the customer portal", parent="known-issues",
         expected_type="troubleshooting", expected_domain="DOMAIN_AND_PRODUCT_KNOWLEDGE", creator="aokafor", images=["sso-loop-error.png"],
         body="<h2>Problem</h2><p>Customers report that after entering their password on the customer portal (portal.example.com) they get sent back to the login page again and again. Mostly Chrome users. Started after the 2026.10 release.</p>"
              '<p><ac:image ac:alt="login loop"><ri:attachment ri:filename="sso-loop-error.png"/></ac:image></p>'
              "<p>Browser console shows: <code>Refused to set cookie: SameSite=None requires Secure</code></p>"
              "<h2>What to do</h2><ul><li>Ask the customer to clear cookies for portal.example.com and try again</li>"
              "<li>If that does not help, ask them to try a private window - if that works it&#39;s an extension blocking third party cookies</li></ul>"
              '<p>Cause is the auth cookie being set without the Secure flag behind the new load balancer. Engineering fix in <ac:link><ri:page ri:content-title="Release 2026.11 notes"/></ac:link>.</p>'
              "<p>Escalate to Tier 2 Support (queue: PORTAL-T2) if a customer is still stuck after clearing cookies.</p>",
         golden=dict(
             summary="After entering their password on the customer portal, customers get sent back to the login page again and again because the auth cookie is set without the Secure flag.",
             product_system="Customer portal (portal.example.com)", applies_to="Since the 2026.10 release; mostly Chrome users",
             symptoms=["After entering their password on the customer portal, customers get sent back to the login page again and again. ⟦IMG-1⟧",
                       "Mostly Chrome users."],
             error_messages=["Refused to set cookie: SameSite=None requires Secure"],
             cause="The auth cookie is being set without the Secure flag behind the new load balancer. Engineering fix in ⟦LINK-1⟧.",
             resolution_steps=[step("Ask the customer to clear cookies for portal.example.com and try again."),
                               step("If that does not help, ask them to try a private window.",
                                    "If that works, it's an extension blocking third party cookies.")],
             workaround=[], escalation="Escalate to Tier 2 Support (queue: PORTAL-T2) if a customer is still stuck after clearing cookies.",
             related=[], unplaced=[])),
    dict(space="PROD", slug="gateway-502", id=200012, title="API gateway returns 502 errors after certificate rotation", parent="known-issues",
         expected_type="troubleshooting", expected_domain="DOMAIN_AND_PRODUCT_KNOWLEDGE", creator="jdoe", labels=["kb-troubleshoot", "kong"],
         body="<p><strong>Applies to:</strong> API Gateway (Kong 3.6) in PROD and UAT</p>"
              "<p>After the quarterly TLS certificate rotation some APIs return HTTP 502 Bad Gateway. Upstream services are healthy.</p>"
              "<table><tbody><tr><th>Code</th><th>Meaning</th></tr><tr><td>502</td><td>Gateway could not complete TLS handshake with upstream</td></tr>"
              "<tr><td>503</td><td>Upstream marked unhealthy by active health checks</td></tr></tbody></table>"
              "<p>Kong error log line:</p>"
              '<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">text</ac:parameter><ac:plain-text-body><![CDATA[upstream SSL certificate verify error: (20:unable to get local issuer certificate)]]></ac:plain-text-body></ac:structured-macro>'
              "<p>The new intermediate CA was not added to the gateway trust bundle.</p>"
              "<ol><li>Add the new intermediate CA to <code>/etc/kong/trusted-ca.pem</code> on every gateway node.</li><li>Reload Kong: <code>kong reload</code></li>"
              "<li>Call the health endpoint for one affected API and confirm 200.</li></ol>"
              "<p>Network team owns the trust bundle - contact them via the NET-OPS queue if you do not have access to the gateway nodes.</p>",
         golden=dict(
             summary="After the quarterly TLS certificate rotation some APIs return HTTP 502 Bad Gateway because the new intermediate CA was not added to the gateway trust bundle.",
             product_system="API Gateway (Kong 3.6)", applies_to="PROD and UAT",
             symptoms=["Some APIs return HTTP 502 Bad Gateway after the quarterly TLS certificate rotation.", "Upstream services are healthy.",
                       "Status codes and their meaning: ⟦TABLE-1⟧"],
             error_messages=["⟦CODE-1⟧"],
             cause="The new intermediate CA was not added to the gateway trust bundle.",
             resolution_steps=[step("Add the new intermediate CA to `/etc/kong/trusted-ca.pem` on every gateway node."),
                               step("Reload Kong.", "`kong reload`"),
                               step("Call the health endpoint for one affected API.", "", "Confirm 200.")],
             workaround=[], escalation="The Network team owns the trust bundle. Contact them via the NET-OPS queue if you do not have access to the gateway nodes.",
             related=[], unplaced=[])),
    dict(space="PROD", slug="churn-definition", id=200020, title="Churn rate definition", parent="prod-home",
         expected_type="business_metric", expected_domain="BUSINESS_METRICS_AND_DEFINITION", creator="aokafor",
         body="<p>Monthly churn rate = customers lost during the month / customers at the start of the month. Excludes trial accounts.</p>"
              "<p>Source table: ANALYTICS_PROD.CORE.CUSTOMER_MONTHLY. Owner: Finance Analytics.</p>"),
    # ------------------------------------------------------------------ TEAM space
    dict(space="TEAM", slug="team-home", id=300001, title="Data Platform Team", parent=None, expected_type="reference",
         expected_domain="UNKNOWN", creator="mchen", body="<p>Team space for the Data Platform team.</p>"),
    dict(space="TEAM", slug="minutes-1117", id=300010, title="Team meeting minutes 2026-11-17", parent="team-home",
         expected_type="meeting_notes", expected_domain="UNKNOWN", creator="mchen", labels=["meeting-notes"],
         body="<h2>Date</h2><p><time datetime=\"2026-11-17\" /></p><h2>Attendees</h2><ul><li><ac:link><ri:user ri:username=\"mchen\"/></ac:link></li><li><ac:link><ri:user ri:username=\"jdoe\"/></ac:link></li></ul>"
              "<h2>Discussion items</h2><table><tbody><tr><th>Item</th><th>Notes</th></tr><tr><td>Snowflake costs</td><td>Up 12% month on month, need to review warehouses</td></tr></tbody></table>"
              "<h2>Action items</h2><ac:task-list><ac:task><ac:task-id>1</ac:task-id><ac:task-status>incomplete</ac:task-status><ac:task-body>John to review warehouse sizes</ac:task-body></ac:task></ac:task-list>"),
    dict(space="TEAM", slug="status-w46", id=300011, title="Weekly status update - week 46", parent="team-home",
         expected_type="status_update", expected_domain="UNKNOWN", creator="jdoe",
         body="<p>RAG status: <strong>Amber</strong></p><p>This week: finished the ETL migration for sales. Next week: start finance models. At risk: UAT environment is unstable.</p>"),
    dict(space="TEAM", slug="brainstorm", id=300012, title="Brainstorm: ideas for self-service analytics", parent="team-home",
         expected_type="brainstorm", expected_domain="UNKNOWN", creator="jdoe",
         body="<ul><li>What if we gave analysts a sandbox schema?</li><li>Semantic layer? dbt metrics vs. something else</li><li>Open question: who pays for compute?</li></ul>"),
    dict(space="TEAM", slug="retro-42", id=300013, title="Sprint 42 retrospective", parent="team-home",
         expected_type="retrospective", expected_domain="UNKNOWN", creator="mchen",
         body="<h2>What went well</h2><ul><li>ETL migration shipped</li></ul><h2>What could be improved</h2><ul><li>Too many unplanned requests</li></ul>"),
    dict(space="TEAM", slug="architecture", id=300020, title="Data platform architecture overview", parent="team-home",
         expected_type="architecture", expected_domain="ARCHITECTURE_AND_GOVERNANCE", creator="mchen", images=["platform-diagram.png"],
         body="<p>The platform ingests data with Informatica and Fivetran into Snowflake. dbt builds the marts. Power BI reads from the marts.</p>"
              '<p><ac:image ac:alt="architecture diagram"><ri:attachment ri:filename="platform-diagram.png"/></ac:image></p>'
              "<p>All production changes follow the architecture review board standard.</p>"),
]


def build() -> None:
    for i, p in enumerate(PAGES):
        folder = ROOT / p["space"] / p["slug"]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "page.xml").write_text(p["body"], encoding="utf-8")
        meta = {k: p[k] for k in ("id", "title", "parent", "expected_type", "expected_domain", "creator") if k in p}
        meta["labels"] = p.get("labels", [])
        if p.get("creator_active") is False:
            meta["creator_active"] = False
        (folder / "meta.yaml").write_text(yaml.safe_dump(meta, sort_keys=False, allow_unicode=True), encoding="utf-8")
        if "golden" in p:
            (folder / "golden.json").write_text(json.dumps(p["golden"], indent=2, ensure_ascii=False), encoding="utf-8")
        for j, name in enumerate(p.get("images", [])):
            (folder / "attachments").mkdir(exist_ok=True)
            (folder / "attachments" / name).write_bytes(png(17 + i * 5 + j))
    print(f"wrote {len(PAGES)} pages to {ROOT}")


if __name__ == "__main__":
    build()

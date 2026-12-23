# Sanitized report fixtures

**All data is synthetic.** These files imitate the *structure* of aggregate reports from
the named implementations, as publicly documented. They contain no real reports, no
customer data and no personal data.

- Domains use reserved names (`*.example`, RFC 2606).
- IP addresses come from documentation ranges (`192.0.2.0/24`, `198.51.100.0/24`,
  `203.0.113.0/24`, `2001:db8::/32`).
- Reporter `org_name` values copy the style each provider uses, so parsing behaves
  realistically.

| File                        | Modeled on                 | What it exercises |
| --------------------------- | -------------------------- | ----------------- |
| `google.xml`                | Google (zip attachment)    | SPF and DKIM aligned pass, `np` tag, `extra_contact_info` |
| `microsoft.xml`             | Microsoft Outlook.com      | `xmlns:xsd`/`xsi`, `<version>`, quarantine disposition, unaligned SPF pass, `envelope_to` |
| `yahoo.xml`                 | Yahoo (gzip attachment)    | Two DKIM results (one aligned, one third-party), forwarded override reason, IPv6 source, `p=reject` |
| `google-tlsrpt.json`        | Google SMTP TLS report (TLS-RPT, RFC 8460; sent gzipped) | MTA-STS policy, three failure types, one without an MX hostname |
| `rfc9990.xml`               | Other: RFC 9990 namespace  | `urn:ietf:params:xml:ns:dmarc-2.0`, `generator`, `testing`, `discovery_method`, strict `adkim` |

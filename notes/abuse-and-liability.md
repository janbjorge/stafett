# Liability for what customers do with Stafett

**Not legal advice.** Written by the engineering side from primary sources
(Lovdata, EUR-Lex, EFTA, Nkom, NSM) on 2026-08-08. Have a Norwegian technology
lawyer review the ToS, AUP and DPA before GA. Statuses marked *moving* below
change; re-check them against the linked source rather than against this file.

Companion to `gdpr.md`, which covers the processor analysis and is not repeated
here.

## The question

Stafett accepts a payload plus an arbitrary HTTPS destination and pushes it
there with retries. Someone will eventually point it at a third party they do
not own — as a bouncer to generate traffic at a site they want down. Can
Stafett be held accountable for that, in Norway/EEA?

Short answer: yes, in identifiable circumstances, and the circumstances are
mostly under our control.

## 1. Safe harbour probably does not cover the delivery itself

Norway implements the eCommerce Directive in
[ehandelsloven (LOV-2003-05-23-35)](https://lovdata.no/dokument/NL/lov/2003-05-23-35).

- **§ 16 (ren videreformidling / mere conduit)** exempts both criminal and
  civil liability, but only where the provider does not initiate the
  transmission, does not select the receiver, and does not select or modify the
  information. Stafett initiates the outbound POST, and adds Standard Webhooks
  signature headers plus `stafett-hops` / `stafett-tenant`. Recital 42 of
  [Directive 2000/31/EC](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:32000L0031)
  limits the exemptions to activity that is "technical, automatic and passive",
  where the provider has "neither knowledge of nor control over" the
  information. Retry policy, scheduling and destination handling are none of
  those. **Assume § 16 does not apply to the delivery.**
- **§ 18 (lagring / hosting)** plausibly does cover the payload while queued:
  criminal liability requires intent, civil liability gross negligence, and
  both are avoided by removing the material promptly once the violation is
  known.
- **§ 19** — no general obligation to monitor. **§ 20** — courts and
  authorities can still order a provider to stop an infringement on other
  grounds.

Practical read: the queued payload is sheltered; the act of delivering it is
not. Everything below assumes no statutory shield on delivery.

## 2. Criminal exposure

[Straffeloven (LOV-2005-05-20-28)](https://lovdata.no/dokument/NL/lov/2005-05-20-28):

- **§ 206 "Fare for driftshindring"** — fine or up to 2 years for whoever "ved
  å overføre … uberettiget volder fare for avbrudd eller vesentlig hindring av
  driften av et datasystem." A flood routed through Stafett is squarely this.
- **§ 15** — a penal provision reaches accomplices automatically ("Et
  straffebud rammer også den som medvirker til overtredelsen"). No separate
  complicity offence is needed to reach us.
- **§ 21 / § 22** — only intentional offences are punishable unless stated
  otherwise, but § 22(c) counts dolus eventualis: holding it possible that the
  conduct fits the offence "og velger å handle selv om det skulle være
  tilfellet."
- **§ 27 / § 28** — foretaksstraff. § 28 lists the factors, and one is whether
  the enterprise could have prevented the offence "ved retningslinjer,
  instruksjon, opplæring, kontroll eller andre tiltak".

**The hinge is abuse-response latency.** Before a credible report, there is no
forsett and no criminal liability. After one, continuing to deliver satisfies
§ 22(c), and § 15 attaches. Nothing else in this document matters as much as
the time between "report received" and "traffic stopped".

**§ 201** (unauthorised dealing with access data or "dataprogram … særlig egnet
som middel til å begå straffbare handlinger") is a low risk for a general
delivery queue, and stays low as long as Stafett is never marketed as a load,
stress or pressure-testing tool.

## 3. Civil exposure

Without the § 16 shield, ordinary Norwegian culpa applies to a victim's claim
for downtime losses. The argument against us would be that the abuse vector was
foreseeable and shipped without controls — the same evidence § 28 weighs.

The faster real-world risk is not litigation: a victim complains to our
upstream, and Fly.io's terms end the discussion long before a court would.

## 4. "But a rented VM could do the same"

True but not exculpatory, and the reasons are worth keeping straight.

Same for both: neither a cloud provider nor Stafett is liable for traffic it
does not know about, and both become accomplices if they keep carrying it after
notice. Large providers are not statutorily immune — they are fast, and they
have documented controls.

Different for Stafett:

- **Amplification.** A VM tenant pays for every byte they send. Stafett turns
  one small enqueue into N outbound requests with retries — a multiplier by
  design, which is exactly what § 206's "volder fare" language is aimed at.
- **Attribution.** VM traffic leaves an address assigned to the tenant's
  project. Stafett traffic leaves our IPs, with our TLS certificate and our
  signature. To the victim, we are the sender; we are the first party named,
  reported and null-routed, and we then have to produce a customer.
- **Foreseeability.** A general-purpose VM has an overwhelming lawful-use
  ratio. "POST this payload to this URL, fast, with retries, no proof you own
  the URL" has a much narrower gap between the advertised feature and the
  abuse.
- **Posture.** Google has payment-verified identity, egress quotas, a published
  AUP, an abuse desk with an SLA and project suspension. Same legal test,
  opposite answer under § 28, until we have the equivalents.

## 5. Not applicable yet (moving)

- **DSA, [Regulation (EU) 2022/2065](https://eur-lex.europa.eu/legal-content/EN/ALL/?uri=CELEX%3A32022R2065)**
  — not Norwegian law. The [EFTA EEA-Lex factsheet](https://www.efta.int/eea-lex/32022r2065)
  still lists it as under scrutiny for incorporation into the EEA Agreement.
  The Norwegian implementation (digitaltjenesteloven) was on
  [høring](https://www.regjeringen.no/no/dokumenter/3112328/id3112328/) with
  Nkom as Digital Services Coordinator and Medietilsynet, Forbrukertilsynet and
  Datatilsynet supervising in their areas
  ([Nkom](https://nkom.no/trygt-internett/dsa/myndigheter-norge)). When it
  lands: Arts 4–6 replace ehandelsloven §§ 16–18, Art 7 adds a Good-Samaritan
  clause (voluntary own-initiative investigation does not forfeit the
  exemption — today's Norwegian law has no equivalent, so be deliberate about
  how voluntary scanning is documented), and Art 8 keeps the no-general-
  monitoring rule.
- **NIS2 / [digitalsikkerhetsloven (LOV-2023-12-20-108)](https://lovdata.no/dokument/NL/lov/2023-12-20-108)**
  and [digitalsikkerhetsforskriften](https://lovdata.no/dokument/SF/forskrift/2025-06-20-1131)
  — in force 2025-10-01, implementing NIS1
  ([NSM](https://nsm.no/aktuelt/ny-digitalsikkerhetslov-i-norge)). Scope is
  providers of essential services plus online marketplaces, search engines and
  cloud services, with an exemption for digital service providers under 50 staff
  and €10M. Stafett is out of scope today. NIS2 itself is not yet implemented
  in Norwegian law and will widen the scope when it is.
- **GDPR** — see `gdpr.md`. One point belongs here: abuse detection restricted
  to metadata (destination host, rates, response codes) keeps us a processor.
  Inspecting payload *content* for our own abuse purposes is our own processing
  purpose and would make us controller for it (Art 28(10)).

## 6. Controls, ranked by risk reduction

| # | Control | Status |
|---|---|---|
| 1 | **Destination ownership verification** (DNS TXT or `/.well-known` challenge per destination host) — removes the bouncer use case outright and is the concrete § 28 answer | not built |
| 2 | **Abuse pipeline**: published contact, identifying `User-Agent`, per-account token on every delivery, documented suspension SLA, logged reports and actions | headers and the public `/abuse` page shipped in ADR 0034, which routes four categories (abuse reports, security vulnerabilities, legal/law-enforcement, data-protection) to one live address, `abuse@stafett.dev` — ADR 0034 never defined four separate mailboxes, see `tier1-legal-drafts.md` for the correction; no response-time commitment is published yet |
| 3 | **Per-destination-host rate cap**, separate from per-tenant caps — an attack needs concurrency at one target, which tenant caps alone do not bound | not built |
| 4 | **No client-IP header forwarding**, so we cannot be used to forge request origin | shipped, ADR 0034 |
| 5 | **SSRF / private-network blocking**, re-checked at delivery time against DNS rebinding | already present (`assert_safe_url`, ADR 0029) |
| 6 | **Loop guard** on delivery chains | already present (`stafett-hops`, ADR 0032) |
| 7 | **AUP + indemnity + unilateral suspension** in the ToS; explicit ban on delivering to hosts the customer does not control | drafted in `tier1-legal-drafts.md`, not yet a page, not lawyer-reviewed |
| 8 | **Payment-verified identity** above a trivial free tier — attribution and churn cost | not built |
| 9 | **Liability / cyber insurance** before GA | not arranged |

## Sources

Every claim above traces to one of these. Retrieved 2026-08-08.

- [Lovdata — ehandelsloven, LOV-2003-05-23-35](https://lovdata.no/dokument/NL/lov/2003-05-23-35) — §§ 16–20, intermediary exemptions and the no-monitoring rule.
- [Lovdata — straffeloven, LOV-2005-05-20-28](https://lovdata.no/dokument/NL/lov/2005-05-20-28) — §§ 15, 21, 22, 27, 28, 201, 204, 205, 206.
- [EUR-Lex — Directive 2000/31/EC (eCommerce)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:32000L0031) — Arts 12–15 and recital 42, the source of ehandelsloven §§ 16–19.
- [EUR-Lex — Regulation (EU) 2022/2065 (DSA)](https://eur-lex.europa.eu/legal-content/EN/ALL/?uri=CELEX%3A32022R2065) — Arts 4–9 as they will apply once incorporated.
- [EFTA EEA-Lex — factsheet 32022R2065](https://www.efta.int/eea-lex/32022r2065) — EEA incorporation status of the DSA.
- [Regjeringen.no — høring, lov om digitale tjenester](https://www.regjeringen.no/no/dokumenter/3112328/id3112328/) — Norwegian DSA implementation track.
- [Nkom — DSA](https://nkom.no/trygt-internett/dsa) and [supervisory split](https://nkom.no/trygt-internett/dsa/myndigheter-norge) — coordinator and sector regulators.
- [Lovdata — digitalsikkerhetsloven, LOV-2023-12-20-108](https://lovdata.no/dokument/NL/lov/2023-12-20-108) and [digitalsikkerhetsforskriften, FOR-2025-06-20-1131](https://lovdata.no/dokument/SF/forskrift/2025-06-20-1131) — scope and thresholds.
- [NSM — ny digitalsikkerhetslov](https://nsm.no/aktuelt/ny-digitalsikkerhetslov-i-norge) — entry into force and covered sectors.
- [EUR-Lex — GDPR (Regulation (EU) 2016/679)](https://eur-lex.europa.eu/eli/reg/2016/679/oj) — Arts 28, 32, 33, 82.
- [RFC 7239 — Forwarded HTTP Extension](https://www.rfc-editor.org/rfc/rfc7239) — why forwarding client-IP headers from a queue is semantically wrong.
- [RFC 6648 — deprecating "X-" prefixes](https://www.rfc-editor.org/rfc/rfc6648) — naming of our own headers.

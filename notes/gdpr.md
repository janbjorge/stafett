# GDPR — Stafett as a processor

**Status:** research complete, nothing implemented. Written 2026-08-08.
**Scope:** the hosted relay (ADR 0024) on one shared Postgres (ADR 0033).

Not legal advice. Every claim below traces to an official source; a Norwegian
privacy lawyer still has to sign the DPA text before it goes to a customer.

## Source policy

Only official publishers are cited: EUR-Lex (OJ), Lovdata (the Norwegian
statute text), EDPB, the European Commission, CURIA, EFTA, Datatilsynet,
ENISA, and dataprivacyframework.gov (US Dept of Commerce). Vendor pages and
law-firm summaries are not load-bearing anywhere in this file. Article text is
quoted from Lovdata rather than paraphrased, because a bulk fetch of the
EUR-Lex HTML returned mis-numbered Article 28 points during research.

Two currency caveats, both checked 2026-08-08:

- The **Digital Omnibus** (COM(2025) 837 final, file 2025/0360(COD),
  19 Nov 2025) is *not adopted*. The Council was still circulating compromise
  texts in May 2026. Design against the current text, not the proposed
  relaxations of Art 30 or the breach threshold.
- **EDPB Guidelines 01/2025 on pseudonymisation** are a consultation draft, not
  a final instrument. Cite Art 32(1)(a) directly instead.

## 1. Role: Stafett is a processor

The customer decides what to enqueue and why, so they are the controller
(Art 4(7)) and we are the processor (Art 4(8)). Nothing in the product changes
that; role allocation follows the factual analysis, not the contract wording
(EDPB Guidelines 07/2020).

Norway is fully inside the GDPR. Personopplysningsloven § 1 incorporates the
Regulation as Norwegian law, and GDPR entered the EEA Agreement through EEA
Joint Committee Decision No 154/2018 of 6 July 2018 (OJ L 183, 19.7.2018,
p. 23). Supervisory authority: Datatilsynet.

## 2. What we actually hold

Verified against the schema and delivery path, not assumed.

| Data | Location | Note |
|---|---|---|
| Job payload | `pgqueuer.payload` (delivery envelope) | arbitrary customer JSON, capped at 2 MiB; deleted with the queue row when delivery succeeds, retained while a job is held in the DLQ |
| Callback headers | `pgqueuer.payload` (delivery envelope) | routinely holds the customer's own bearer tokens — this makes us a secret store; same lifetime as the payload |
| Destination URL | `stafett_jobs.url` | identifiers and PII often sit in path or query; **retained for the life of the job row**, including after delivery |
| Error strings | `pgqueuer_log.traceback` | can embed the destination URL; append-only and retained indefinitely |
| Recurring payload/headers | `stafett_schedules` | lives indefinitely by design |

All of it sits in one shared Postgres across every tenant (ADR 0033), with soft
tenancy only and RLS still unimplemented.

Two things changed for the better under ADR 0036, and one hazard remains:

- The payload and callback headers are no longer duplicated into a Stafett
  table. There is **one** copy, in the queue entry, and the engine deletes it on
  successful delivery — so the highest-risk data now has a bounded lifetime by
  construction rather than by a purge job we have not written.
- The customer's response body is **no longer stored at all**. The 512-byte
  snippet is still captured in memory to classify a delivery, but the table that
  persisted it is gone.
- `pgqueuer_log` retains an error string and traceback per failed attempt
  indefinitely, and nothing prunes it. That is the remaining unbounded store of
  potentially identifying text, and an erasure request has to reach it.

## 3. Load-bearing provisions

Quoted from Lovdata's text of the incorporated Regulation.

| Provision | Text | Consequence |
|---|---|---|
| Art 28(2) | "Databehandleren skal ikke engasjere en annen databehandler uten at det på forhånd er innhentet særlig eller generell skriftlig tillatelse til dette fra den behandlingsansvarlige." | Fly.io must be named and authorised in the DPA, with change notice and an objection right |
| Art 28(3)(a) | "behandler personopplysningene bare på dokumenterte instrukser fra den behandlingsansvarlige" | see §6 on wording |
| Art 28(3)(g) | "sletter eller tilbakeleverer alle personopplysninger til den behandlingsansvarlige etter at tjenestene knyttet til behandlingen er levert" | we cannot honour this today |
| Art 28(3)(h) | "gjør tilgjengelig for den behandlingsansvarlige all informasjon som er nødvendig for å påvise at forpliktelsene fastsatt i denne artikkel er oppfylt" | evidence duty; drives the audit log and the accuracy of public claims |
| Art 30(2) | processor keeps a protocol covering categories of processing, transfers, and "en generell beskrivelse av de tekniske og organisatoriske sikkerhetstiltakene nevnt i artikkel 32 nr. 1" | we owe our own RoPA |
| Art 30(5) | exemption for under 250 employees lapses where processing "ikke skjer leilighetsvis eller omfatter særlige kategorier av opplysninger som nevnt i artikkel 9 nr. 1" | **the exemption does not apply** — a delivery queue is continuous |
| Art 33(2) | "Etter å ha fått kjennskap til et brudd på personopplysningssikkerheten skal databehandleren uten ugrunnet opphold underrette den behandlingsansvarlige." | we have no 72h clock; the 72h in Art 33(1) is the controller's, to the SA. Put a concrete number (24h is market standard) in the DPA |
| Art 37(1)(c) | DPO mandatory where "den behandlingsansvarliges **eller databehandlerens** kjernevirksomhet består av behandling i stor skala av særlige kategorier" | named for processors — see §4 |

## 4. Sensitive data is the fork in the road

Datatilsynet: Art 9 data is prohibited by default and needs *dobbelt grunnlag*
— an Art 9(2) exception **and** an Art 6 basis. They also flag CJEU C-21/23
(*Lindenapotheke*), where online-pharmacy purchase data counted as health data.
That is the worst case for us: a customer relaying ordinary e-commerce orders
can turn our payload column into Art 9 data without ever telling us.

The DPO trap is real. WP243 rev.01 (endorsed by EDPB Endorsement 1/2018) treats
"core activities" as those where processing forms an inextricable part of the
activity, and excludes only genuine support functions like IT and payroll.
Storing customer payloads *is* our inextricable activity, so the ancillary-
function escape does not apply. There is no quantitative threshold for "large
scale"; the test weighs volume, number of data subjects, duration and
geography. The only lever we control is keeping Art 9 data out.

**Decision to make.**

- **A. Exclude Art 9 in the AUP (recommended).** Terms forbid special-category
  data and push customers to the reference pattern: enqueue
  `{"order_id": "..."}` and let the callback fetch the real record from their
  own database. We stay a transport. This shrinks the blast radius; it does not
  eliminate it, because the destination URL, headers and identifiers are still
  personal data.
- **B. Accept it.** Full Art 32 programme, app-layer encryption, DPIA
  assistance, likely a DPO, audit rights, pen tests. Only worth doing if a
  paying customer funds it.

## 5. Transfers

`primary_region = "ams"` (`deploy/fly.toml:7`) does not remove Chapter V from
scope. EDPB Guidelines 05/2021 v2.0 sets three cumulative criteria for a
transfer and states the importer's own Art 3 status is irrelevant.

EDPB Opinion 22/2024 puts the paperwork on us specifically: where a transfer
outside the EEA happens between (sub-)processors, "the processor acting as
exporter should prepare the relevant documentation (transfer ground, transfer
impact assessment, supplementary measures)." That is our TIA to write, not
something inherited from Fly or pushed onto customers.

Transfer tool: SCCs under Commission Implementing Decision (EU) 2021/914 of
4 June 2021 (OJ L 199, 7.6.2021, p. 31), **Module 3** for processor-to-
sub-processor. SCCs only work where the importer's processing is not itself
subject to GDPR.

**Do not build a transfer strategy that only works if the DPF survives.** The
General Court dismissed *Latombe v Commission*, T-553/23, on 3 Sept 2025
(ECLI:EU:T:2025:831), but an appeal was lodged 31 Oct 2025 (OJ C_202506610).
Implementing Decision (EU) 2023/1795 remains in force pending appeal. SCCs plus
a TIA are the standing basis; DPF, if Fly is certified, is a bonus.

## 6. Contract drafting notes

- EDPB Opinion 22/2024 recommends the Art 28(3)(a) formulation be used verbatim
  or in very similar terms, and takes a deliberately cautious view of variants
  such as "unless required by law **or binding order of a governmental body**".
  Check for that phrasing if we ever copy a US vendor's DPA template.
- The same Opinion holds that a controller is *not* required to systematically
  request sub-processing contracts — so customers asking for our Fly contract
  can be answered with the subprocessor register and our TIA instead.
- Datatilsynet publishes a databehandleravtale template worth diffing against
  whatever we draft.

## 7. Retention and erasure

Datatilsynet is explicit that deletion reaches backups — data must go "fra
kundesystemet og fra eventuelle sikkerhetskopier" — while accepting that "en
passende rotasjonstid på sikkerhetskopien vil være en tilfredsstillende metode
for sletting". Erasure normally within one month.

So: state a backup rotation window in the DPA rather than promising surgical
deletion from snapshots, and make sure Fly's actual snapshot retention matches
the number we publish.

The retention policy already drafted in `notes/pricing/README.md` (payload 3d,
history 14d, DLQ 30d) satisfies Art 5(1)(e) and the storage cost lever at the
same time. Implement it once, cite it twice.

## 8. Findings against the code

| # | Finding | Anchor | Basis |
|---|---|---|---|
| 1 | No erasure exists. `DELETE /jobs/{id}` is cancel, not delete | `backend/src/stafett/domain/jobs/service.py:65-67` | Art 28(3)(g), Art 17 |
| 2 | No retention anywhere in the schema | `backend/migrations/0001_schema.sql` | Art 5(1)(e); Datatilsynet lagringsbegrensning |
| 3 | Payload and callback headers stored plaintext in a shared DB | `stafett_jobs.payload`, `.headers` | Art 32; ENISA cryptographic measures |
| 4 | UI claims payloads are "never stored" — false at the storage level | `backend/src/stafett/adapters/web/templates/job_detail.html:36-42` | Art 28(3)(h); accountability |
| 5 | 512 B of the customer's response body captured by default | `backend/src/stafett/adapters/http/callbacks.py:16,46` | Art 5(1)(c); EDPB Guidelines 4/2019 |
| 6 | RLS absent; soft tenancy is the only isolation | ADR 0033 | Art 5(1)(f), Art 32 |
| 7 | One global operator password, no per-admin identity, no audit log | `backend/src/stafett/config.py:44` | Art 32; Art 28(3)(h) |
| 8 | No RoPA, no DPA, no subprocessor list | — | Art 30(2), Art 28(3) |
| 9 | No TIA for the Fly transfer | — | EDPB Opinion 22/2024 |

On #4: non-display is not non-storage. The notice renders on every job page and
is the kind of public claim a controller relies on when assessing us under
Art 28(1). Fix the copy regardless of what else happens.

On #5: EDPB Guidelines 4/2019 v2.0 defines "by default" as covering
"configuration values or processing options pre-set in a system … that affect
how much personal data is collected, the extent of processing, retention
period, and accessibility". Harvesting response bodies unless told otherwise is
exactly a default-setting failure, and it is a one-line fix.

## 9. Order of work

1. Retention, real hard-delete, tenant purge — covers findings 1, 2, and the
   pgqueuer/schedules copies
2. Fix the false UI and docs copy (4)
3. RLS, per-operator auth, admin audit log (6, 7)
4. Encrypt payload and headers at rest; default `response_snippet` off (3, 5)
5. DPA, subprocessor register, RoPA, AUP clause on Art 9
6. Verify Fly's DPF status, then SCC Module 3 and the TIA (9)

Pre-alpha is the cheap moment for all of it.

## 10. Open items — not verified from a tier-1 source

1. **Fly.io DPF certification status.** The participant list is JS-rendered and
   the JSON endpoint returned 404. Check
   <https://www.dataprivacyframework.gov/s/participant-search> manually, search
   both "Fly.io" and the legal entity name, and file a dated screenshot. If
   absent, SCCs Module 3 plus a TIA are mandatory rather than belt-and-braces.
2. **Datatilsynet's Art 35(4) list contents.** Confirmed to exist and to be the
   first check when assessing whether a DPIA is mandatory, but the list items
   themselves did not surface. Pull the page before writing DPIA-assistance
   language into the DPA.
3. **Fly.io's DPA terms.** Vendor document, so tier-2 by our own rule. Obtain
   it, file it, and check its Art 28(3)(a) clause against §6 above.
4. **Whether the Latombe appeal has been assigned a C-…/25 number or heard.**
   Re-check before publishing any transfer statement.

## Sources

Law and case law

- GDPR, OJ L 119, 4.5.2016 — <https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng>
- Art 28 — <https://lovdata.no/lov/2018-06-15-38/gdpr/ARTIKKEL_28>
- Art 30 — <https://lovdata.no/lov/2018-06-15-38/gdpr/ARTIKKEL_30>
- Art 33 — <https://lovdata.no/lov/2018-06-15-38/gdpr/ARTIKKEL_33>
- Art 37 — <https://lovdata.no/lov/2018-06-15-38/gdpr/ARTIKKEL_37>
- personopplysningsloven — <https://lovdata.no/lov/2018-06-15-38>
- EEA Joint Committee Decision 154/2018 — <https://eur-lex.europa.eu/eli/dec/2018/1022/oj>
  and <https://www.efta.int/sites/default/files/documents/legal-texts/eea/other-legal-documents/adopted-joint-committee-decisions/2018%20-%20English/154-2018.pdf>
- SCCs, Decision (EU) 2021/914 — <https://eur-lex.europa.eu/eli/dec_impl/2021/914/oj/eng>
- T-553/23 *Latombe* — <https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=celex:62023TJ0553>
- Latombe appeal notice, OJ C_202506610 — <https://eur-lex.europa.eu/legal-content/EN/TXT/PDF/?uri=OJ:C_202506610>

Regulator guidance

- EDPB Guidelines 07/2020, controller and processor — <https://www.edpb.europa.eu/system/files/documents/2023-10/EDPB_guidelines_202007_controllerprocessor_final_en.pdf>
- EDPB Opinion 22/2024, processors and sub-processors — <https://www.edpb.europa.eu/system/files/2024-10/edpb_opinion_202422_relianceonprocessors-sub-processors_en.pdf>
- EDPB Guidelines 05/2021 v2.0, Art 3 / Chapter V interplay — <https://www.edpb.europa.eu/system/files/2023-02/edpb_guidelines_05-2021_interplay_between_the_application_of_art3-chapter_v_of_the_gdpr_v2_en_0.pdf>
- EDPB Guidelines 9/2022 v2.0, breach notification — <https://www.edpb.europa.eu/system/files/2023-04/edpb_guidelines_202209_personal_data_breach_notification_v2.0_en.pdf>
- EDPB Guidelines 4/2019 v2.0, Art 25 — <https://www.edpb.europa.eu/sites/default/files/files/file1/edpb_guidelines_201904_dataprotection_by_design_and_by_default_v2.0_en.pdf>
- WP243 rev.01, DPOs — <https://ec.europa.eu/information_society/newsroom/image/document/2016-51/wp243_en_40855.pdf>
- WP29 Position Paper on the Art 30(5) derogation — <https://www.edpb.europa.eu/our-work-tools/our-documents/guidelines/position-paper-derogations-obligation-maintain-records_en>
- ENISA, recommended cryptographic measures — <https://www.enisa.europa.eu/publications/recommended-cryptographic-measures-securing-personal-data>

Datatilsynet

- Databehandleravtale — <https://www.datatilsynet.no/rettigheter-og-plikter/virksomhetenes-plikter/hvordan-lage-en-databehandleravtale/>
- Særlige kategorier — <https://www.datatilsynet.no/rettigheter-og-plikter/virksomhetenes-plikter/om-behandlingsgrunnlag/spesielt-om-sarlige-kategorier-av-personopplysninger/>
- Lagringsbegrensning — <https://www.datatilsynet.no/rettigheter-og-plikter/personvernprinsippene/grunnleggende-personvernprinsipper/lagringsbegrensning/>
- Sletting, inkludert sikkerhetskopier — <https://www.datatilsynet.no/personvern-pa-ulike-omrader/kundehandtering-handel-og-medlemskap/nettbutikker-og-kundeopplysninger/>
- Når må man gjennomføre en DPIA — <https://www.datatilsynet.no/rettigheter-og-plikter/virksomhetenes-plikter/vurdering-av-personvernkonsekvenser/nar-ma-man-gjennomfore-en-vurdering-av-personvernkonsekvenser/>

Other

- Digital Omnibus proposal — <https://digital-strategy.ec.europa.eu/en/library/digital-omnibus-regulation-proposal>
- EDPB/EDPS on the Digital Omnibus — <https://www.edpb.europa.eu/news/news/2026/digital-omnibus-edpb-and-edps-support-simplification-and-competitiveness-while_en>
- DPF participant search — <https://www.dataprivacyframework.gov/s/participant-search>

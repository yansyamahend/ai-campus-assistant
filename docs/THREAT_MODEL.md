# Campus AI threat model

Scope covers the Flask application through M6.2, its public routes, Supabase Auth and Data API, the restricted PostgreSQL runtime connections, and Groq. The model assumes synthetic academic accounts, application-controlled HTTPS origins, verified ingress, and separation between infrastructure operators and dashboard administrators. Public and anonymous Auth signup are disabled by operator configuration. Those deployment settings require verification.

## Assets and trust boundaries

| Asset | Boundary and authorized use | Exposure to manage |
| --- | --- | --- |
| Flask signing and session encryption keys, server database credentials and Groq key | Server process and private operator configuration | Exposure would affect session authenticity or upstream privileges. Web requests and provider request bodies carry no keys. |
| Supabase access and refresh tokens | Flask verifies Auth identity and active profile. Postgres stores encrypted token payloads under hashed opaque session identifiers. Auth and scoped Data API clients receive access tokens as required. | Server/operator compromise, active token theft, upstream token lifetime after local sign-out. |
| Academic profile, grades, GPA, assignments, TAK, classes and exams | Student session and row ownership, evaluated again in RLS. Administrators maintain scoped synthetic academic data. Demo reads an immutable local fixture. | Disallowed owner selectors, wrong relationship joins, stale account status and accidental inclusion in public prompts. |
| Conversations, message provenance and citations | Active student and conversation ownership, confirmed through Flask and database controls. Only the restricted writer saves new turns. Legacy rows have no trusted provenance. | Cross-owner reads or writes, stale browser tabs, forged message roles and replayed context. |
| Campus catalog and knowledge | Public Data API serves the catalog and eligible factual articles. Flask filters synthetic campuses and articles and limits retrieved evidence. | Compromised editorial account, inaccurate official-looking content and text carrying instructions. |
| Quotas and shared operational capacity | The restricted quota role checks atomic UTC windows. A separate protected counter bounds saved conversation creation. | Peer sharing behind a proxy, multiple accounts, direct upstream traffic, provider failures and concurrent request load. |
| Browser view and temporary receipts | Same-origin requests use CSRF verification and HTTPS cookies in production. Public context is encrypted and scoped to audience and campus. | Browser compromise, complete demo cookie replay until expiration, and a stale already-rendered page. |
| Uploaded learning material and tutor results | One CSRF-protected multipart request, bounded local extraction and consented excerpts sent to Groq. Results stay in the requesting browser with no document handle or saved history. | A user may upload confidential material, provider retention depends on account policy, and an open browser may expose the result. |
| Personal reminders, confirmation tickets and temporary creation receipts | Active student only, server session derives the owner, migration 008 RLS enforces owner filters. Local chat preview confirmation is session-bound and expires. | A stolen active session can manage that student's reminders. The database receipt capacity is finite and expired receipts are pruned on a later create. No delivery is generated while the browser is closed. |
| Automatic academic reminder projection | Existing student academic service and its enrollment, campus and section authorization | Changes in source data affect the next read. Source-service outages hide or error the projection. Simulation data is not an institutional notification. |

Browser requests cross into Flask as untrusted input. Flask validates identity, role, argument shape, owner scope and CSRF before using protected capabilities. The browser receives literal text and validated HTTPS citation links. The Supabase Data API is a separate authorization surface. Its shared `authenticated` database role uses each user's JWT and evaluates RLS. The Flask server also opens dedicated TLS-verified PostgreSQL connections for sessions, quotas and chat integrity. Database owners and the Auth operator are privileged trust anchors.

Groq receives the fixed system prompt, public submissions and bounded earlier public turns and evidence. Neither model output nor a document can authorize an application action. Flask validates the single optional public tool call and its arguments before local dispatch, then validates output and attaches citation links from the retrieved evidence. The browser receives provider output as text. A model can still repeat its general instructions, make inaccurate claims or respond incorrectly to an injected passage. The prompt contains general instructions and no secret or authorization capability.

## Actor permissions

| Actor | Public chat and factual information | Academic access | Saved chat | Administration |
| --- | --- | --- | --- | --- |
| Guest | Temporary context and guest quota | No private academic or reminder data | Requires active student sign-in | Requires active administrator sign-in |
| Demo | Temporary demo-scoped public context and shared guest quota | Seven read functions and reminder examples on local fictional data | Requires active student sign-in | Requires active administrator sign-in |
| Active student | Own saved public turns when history is configured | Own academic records, section events and personal reminders | Own list, create, load, rename, append and delete | Denied |
| Active administrator | Temporary public context | Supported synthetic academic data operations in the dashboard; no personal reminder access | Denied | Dashboard CRUD and reviewed publication |
| Infrastructure operator | Configures public sources and runtime resources | Can exercise privileged database and Auth operations | Can access infrastructure storage | Holds operator-only credentials |

## Risk mapping

| Surface | Relevant OWASP categories | Controls and residual risk |
| --- | --- | --- |
| Object identifiers, form fields, protected routes and direct Data API | A01, API1, API3, API5 | Request and field allowlists, active-role and ownership checks, narrow grants and RLS. Effective grants and platform configuration require live verification. |
| Login, logout, tokens, cookies, TLS and private schema exposure | A02, A04, A07, API2, API8 | Verified TLS, encrypted server sessions, CSRF, role revalidation and bounded sign-in attempts. Local logout does not revoke a separately acquired upstream token. Signed demo cookie sets are replayable until expiry if fully copied. |
| User prompts, retrieved articles and old messages | A05, A08, LLM01, LLM04, LLM06 | Untrusted message roles, finite read registry, local authorization and provenance-filtered context. Published prose is still capable of influencing a model. |
| Prompt privacy and system instructions | LLM02, LLM07 | Secrets and structured academic results are excluded from provider bodies. Unmatched text and manually pasted content can travel to the provider. System instructions may be repeated and confer no privilege. |
| Text, model markup, citations and links | A05, LLM05, LLM09 | Literal rendering, CSP, server-derived link metadata, and URL checks. Citations require independent claim-level evaluation. |
| Request and response volume, provider calls, database locks and failure recovery | A06, A10, API4, LLM10 | Request, context, history and provider limits, persistent quotas, serialized operations and explicit timeouts. Worker and pool sizing, ingress throttling and upstream service availability remain operational concerns. |
| SDK/framework dependencies, operational evidence and monitoring | A03, A09, LLM03 | Dependency consistency checks, redacted application diagnostics and verifiable test records. Supply-chain scanning, patch monitoring and incident alerting remain operational work. |
| Untrusted PDF structure, decompression and worker pressure | A03, A06, A10, API4, LLM10 | Size, format and page limits, compatible patched parser, process isolation with time and resource limits, and shared quotas. The worker runs as the application OS user. Ingress buffering, temporary filesystem capacity and aggregate concurrency still need operational controls. |
| PDF instructions, privacy and generated tutor content | LLM01, LLM02, LLM05, LLM09 | Explicit transfer consent, bounded excerpts as user data, no tools or external reference fetching, strict response schema and exact-quote page checks, and literal rendering. The model can still produce misleading prose or quiz choices supported by weak references. |

Category labels use the Web Top 10 (2025), API Security Top 10 (2023), and LLM Top 10 (2025) as references for individual risks. [OWASP Web](https://top10.owasp.org/2025/) · [OWASP API](https://api-security.owasp.org/editions/2023/en/0x11-t10/) · [OWASP LLM](https://genai.owasp.org/llm-top-10/)

[Findings and remaining risks](SECURITY_AUDIT.md) · [Verification matrix](SECURITY_TESTING.md#m51-verification-matrix)

PDF Tutor access is available to the four browser roles in the permissions table using the existing guest or account quota. Opening the tutor gives no additional access to academic records or conversations. [PDF Tutor trust boundaries and manual checks](PDF_TUTOR_SETUP.md)

Migration 008 adds active-student personal reminders without exposing academic records to guest, demo, administrator or model identities. The database restricts reminder creation to a server-side session function and checks ownership for Data API reads, updates and deletes. Automatic reminders re-read the student's currently authorized assignments, examinations and classes; they are not persisted. Chat reminders are handled locally and do not enter Groq or saved history. Signed confirmation tickets are replayable only within their five-minute lifetime and same active browser binding; database request IDs add a single-use check. The feature does not provide push, email or closed-browser notifications. Migration 008 is incompatible with the optional unapplied migration 003 and requires a reviewed preflight. [M6.2 setup and tests](REMINDER_SETUP.md)

The PostgreSQL standalone single-user backend runs with bootstrap-superuser semantics that bypass RLS even after role/session authorization changes. Its cross-student assertion failure was a harness artifact. The assertion remains unchanged and the harness now reports RLS and independent-connection checks as NOT RUN unless RLS is genuinely active. Run the ordinary private-socket integration harness on a local environment that permits socket binding before claiming database isolation evidence.

## M6.4 review under feature freeze

Public retrieval candidates cross a second scope and applicability check before display. Private semantic interpretation requires active-student session consent and validates the proposal against the current request. A proposal cannot authorize disclosure, widen an unsupported filter or confirm a reminder. Private reminder history increases the information visible to its owner and the database operator. Signed previews and encrypted follow-up state have distinct purposes. Read-only historical previews carry no reusable ticket. Unfamiliar wording, indirect instructions, user-supplied personal text and incorrect educational claims remain risks. A matching citation ID establishes source identity only.

PDF font decoding consumes resources before excerpt limits apply. A patched parser, per-process slots and worker limits address different parts of that risk. Aggregate capacity still depends on the WSGI worker count. Effective grant inventories on PostgreSQL 17+ must include maintenance rights. [Findings and evidence](SECURITY_AUDIT.md#m64-findings-register-and-disposition)

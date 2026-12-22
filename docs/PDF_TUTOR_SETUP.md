# M6.1 PDF Tutor and practice quizzes

Open **PDF Tutor** from the navigation at `/tutor`. Guests, anonymous Demo Mode visitors, active students and active administrators can use it within their existing AI quota. Each request takes one PDF and one task. Choose a beginner-friendly explanation, summary, a question about the document or a 5- or 10-item practice quiz. Responses support Bahasa Indonesia and English.

## Local setup

Use Linux or WSL and a supported stable pypdf 7.x release at least 7.3.1. The CMap memory advisory affects text extraction in earlier versions. The app disables uploads when the installed library fails the gate. Check the installed parser before running fixture tests. The release checklist requires real extraction on the selected wheel. [Maintainer advisory](https://github.com/py-pdf/pypdf/security/advisories/GHSA-q6rc-4jr6-xr5p) · [Release checks](RELEASE_READINESS.md)

```sh
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
.venv/bin/python -c 'from app.tutor_pdf import parser_available; assert parser_available()'
FLASK_SKIP_DOTENV=1 .venv/bin/python -m pytest -q
```

Use the existing operator-managed Flask, session, quota and Groq settings for a local end-to-end run. The tutor requests strict JSON Schema output from the default `openai/gpt-oss-20b` and from `openai/gpt-oss-120b`. Other configured models use JSON Object Mode and must support it. Both modes use local validation. The tutor introduces no migration, storage bucket or additional credentials. [Local configuration and startup](AI_SETUP.md) · [Groq structured output support](https://console.groq.com/docs/structured-outputs)

## Upload handling and privacy

- Maximum file size is 5,000,000 bytes. The multipart body cap allows an additional 32 KiB for form fields and framing. The file must start with a supported PDF signature, have a valid catalog and page tree, and contain at most 20 pages. Use PDFs containing selectable text. The tutor rejects encrypted, malformed, image-only and unsupported files such as portfolios, embedded-file collections and XFA forms. The basic file-extension and MIME checks supplement byte and structural validation.
- Flask verifies the CSRF header before parsing multipart data. File data is read from a request-scoped upload stream and passed to a fresh Python subprocess over stdin. The subprocess uses a minimal environment, a 6-second wall-clock deadline, 3 CPU seconds, a 256 MiB address-space limit, a 256 KiB output file limit, at most 32 file descriptors and no core dumps. Extraction has two slots per application process. The worker extracts page text without rendering or interpreting PDF JavaScript, links, forms or attachments. Python audit hooks deny socket and subprocess operations. These controls limit resource usage, and the parser still runs as the application OS user.
- Werkzeug may spool the upload to an OS temporary file. The upload stream closes after the bounded read or on request cleanup. Worker output uses an OS temporary file closed on success, rejection, timeout and failure. No document identifier, server-side result store, bucket, or chat-history entry is created. The app does not log excerpts. Treat the browser, hosting diagnostics, crash dumps and infrastructure backups according to your operational privacy settings. This workflow does not guarantee physical erasure or prevent screenshots, copies or browser extensions from reading displayed content.
- Consent starts unchecked and is required for each request. The user message sent to Groq includes the task, selected language, the question or quiz size if applicable, and bounded page excerpts. The integration sends neither the original PDF nor its filename, and includes no app-derived identity, chat history, academic results or tool schemas. Upload only material you have permission to share. Keep passwords, private academic records and confidential documents out of the upload and question fields.
- Groq describes default inference handling and exceptions for reliability analysis and abuse investigation. Its documentation says retained customer data for those purposes can be held for up to 30 days unless the law requires longer. Confirm the settings and policies of the account used for the tutor before processing sensitive material. Campus AI does not verify an account's Zero Data Retention settings. [Groq data controls](https://console.groq.com/docs/your-data)

## Coverage, references and quizzes

The worker retains up to 6,000 UTF-8 bytes per page and compares plain and layout extraction within the same subprocess limits. A synthetic coordinate-positioned Python example gained indentation and a paragraph break in layout mode. A formula with a separately positioned superscript was reordered differently by both modes, while a formula with an encoded superscript was preserved in both. Flask uses layout for clearer indentation or paragraph breaks when the non-whitespace characters agree in order. Agreement can still hide extraction errors. [pypdf extraction modes and limitations](https://pypdf.readthedocs.io/en/stable/user/extract-text.html)

Flask assigns request-local evidence IDs to excerpts of up to 420 characters. Chunks favor paragraph, line or word boundaries and overlap by about 100 characters or more when a nearby boundary is available. The provider request uses the existing 14,000-token conservative input estimate. If the full evidence exceeds the budget, questions rank excerpts by matched terms and consider up to eight pages. Other tasks distribute excerpts across pages. The display reports limited coverage when text is clipped or omitted. Flask resolves a valid reference to the exact normalized excerpt sent to the provider.

### Reading documents with mixed prose and equations

A summary, explanation, conceptual question or quiz can use readable sentences even when a nearby equation is damaged. In this path the server selects up to 20 verbatim sentences per page, applies the existing request budget and omits uncertain notation. The result identifies this limited coverage. Each citation resolves to a sentence actually sent to the provider. Unpunctuated notes, short fragments and prose containing numbers may be skipped.

Recognized requests for exact calculations or conditions require reliable notation. If the extraction signals damage, the tutor conservatively abstains even if another page contains an intact formula. For supported math answers the server requires eligible formula citations and displays the source before the derivation. Explicit requests to interpret a diagram receive a text-only limitation. Both local abstentions avoid a provider call. An empty, valid model response means the excerpts provided insufficient evidence. Malformed output or an unknown citation returns HTTP 502 with a validation message.

These checks establish excerpt identity. Human review is still needed to assess whether a sentence supports a claim or whether an equation survived extraction correctly. The worker has no OCR or visual interpretation. The provider receives untrusted excerpts and has no tools.

## Diagnostic codes

The application records the fixed code in the log message and in the `reason_code` logging field. A rejected text field adds an allowlisted `tutor_field` value of `section_text`, `quiz_question`, `quiz_choice` or `quiz_explanation`. Capture warnings and INFO for `app.tutor_service` to record insufficient evidence. These records carry no file names, document text, questions, raw provider replies or credentials.

| Code | Meaning |
| --- | --- |
| `TUTOR_INVALID_JSON`, `TUTOR_INVALID_SCHEMA` | JSON decoding failed or the response shape was rejected. |
| `TUTOR_TEXT_INVALID_TYPE`, `TUTOR_TEXT_LENGTH_EXCEEDED`, `TUTOR_TEXT_EMPTY`, `TUTOR_TEXT_FORBIDDEN_CHARACTERS` | A text field had the wrong type, exceeded its limit, had no visible text, or contained a forbidden character. |
| `TUTOR_INTERNAL_REFERENCE` | Generated prose contained an internal evidence ID. |
| `TUTOR_REFERENCE_MISMATCH` | The evidence ID was missing from the supplied excerpts or had the wrong type. Unexpected page and quote fields are schema errors. |
| `TUTOR_FORMULA_UNCERTAIN`, `TUTOR_FORMULA_EVIDENCE` | The tutor abstained before calling Groq because the requested notation could not be established, or the model failed formula citation validation. |
| `TUTOR_UNSUPPORTED_NOTATION` | Output in prose-only mode included digits or a screened notation symbol. |
| `TUTOR_QUIZ_COUNT`, `TUTOR_INSUFFICIENT_EVIDENCE` | A partial quiz was rejected or the model explicitly reported that evidence was insufficient. |
| `TUTOR_INCOMPLETE_RESPONSE`, `TUTOR_RESPONSE_TOO_LARGE`, `TUTOR_PROVIDER_ERROR` | Non-final response or attempted tool call, response size limit, or an upstream completion error. |
| `PDF_ENCRYPTED`, `PDF_MALFORMED`, `PDF_UNSUPPORTED`, `PDF_PAGE_LIMIT`, `PDF_NO_TEXT` | The extractor rejected the file. |
| `PDF_RESOURCE_LIMIT`, `PDF_EXTRACTION_TIMEOUT`, `PDF_EXTRACTION_BUSY`, `PDF_EXTRACTION_UNAVAILABLE` | A worker was terminated or exceeded a resource bound, timed out, had no free slot, or could not produce an extraction result. |

The server validates the quiz count, each field, four distinct choices and one integer answer index per item. The prompt asks for self-contained questions, one semantically correct choice, explicit numeric boundaries and no synonymous distractors. The server rejects normalized duplicates. Detecting paraphrased questions, alternative names and overlapping grading rules still requires semantic review. The browser compares each selection against the answer index and reveals the explanation and reference after scoring. The answer key is present in the current page response for practice. No academic grades or scores are saved. A request for a new PDF result requires a new upload and confirmation.

## Manual verification after source review

1. Confirm the runtime gate passes and restart using the project’s configured launch command. Use warning and INFO logs as described above before any authorized live retest.
2. Open `/tutor` in a local browser with test configuration. Use a harmless selectable-text PDF with two or more pages. Confirm that the form starts with consent unchecked and that submitting without consent sends no request. If you choose to exercise Groq, use an authorized test key and an isolated quota database, and expect real quota consumption.
3. Run each task with the fixture. Check Indonesian and English output, page numbering against the PDF, exact quotes, abstention on a question unrelated to the file, and the coverage message with a dense document. Generate both quiz sizes, select a mix of correct and incorrect choices, and compare the score manually. Check the controls with keyboard navigation, a narrow viewport and both theme preferences.
4. Try a renamed text file, a file over 5 MB, a 21-page text PDF, an encrypted PDF and an image-only PDF. Expect clear rejections and no provider call. A PDF that passes the initial file checks can consume an application quota unit even if extraction rejects it.
5. Verify the shared quota in isolated test settings. Consume a guest allowance in chat, enter or exit Demo Mode and confirm the tutor sees the same remaining browser, IP and global allowance. Use the existing synthetic accounts to verify that an active session uses the account bucket and that an expired session is rejected. Check `Cache-Control: no-store` and confirm tutor output does not appear in saved chat. Open the tutor in a second account tab, then sign out through the first tab and verify the tutor view is cleared.
6. Review the HTTP boundary with your development tools. Check that a missing CSRF header and missing consent are rejected, that the upload payload goes only to `/api/tutor`, and that the server keeps filename, user identity and document data out of persistent storage and diagnostics. Check POSIX limits and cleanup by running `tests/test_pdf_tutor.py`. Full browser behavior, provider compatibility and production ingress or diagnostics settings require separate verification.
7. Retest Explain and Ask with a selectable continuity fixture. Confirm both branches appear before the derivation `2 + a = 4a − 1`, which gives `a = 1`. Try a fixture with a misplaced superscript and expect an explicit abstention when no formula evidence is eligible. For the programming fixture, check that Explain includes meaningful steps and preserves code indentation. Try both quiz sizes and review each choice for synonymous answers and incomplete score ranges. Record the task, HTTP status, fixed diagnostic code and allowlisted field for failures. Retest the reported documents only if you have permission to send excerpts to Groq. Keep documents, questions and raw responses out of the report.

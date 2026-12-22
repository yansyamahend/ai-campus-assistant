# Campus AI research method

**Study title**

Pemanfaatan Artificial Intelligence sebagai Asisten Digital dalam Meningkatkan Efisiensi Pelayanan Informasi Kampus

## Research questions and measures

1. How does retrieval with reviewed public campus sources affect the correctness, grounding, and citation quality of answers from the same LLM?
2. How do task time and completion success differ between manual retrieval from official sources and Campus AI?
3. How do participants rate the usability of each information-seeking condition using the System Usability Scale (SUS)?

The benchmark compares baseline LLM and RAG responses. Its observation is a question, trial and condition. The usability study compares people performing information-seeking tasks. Its observations are clustered by participant. Count unique questions and participants separately from repeated observations. Treat the PRD targets as pre-study targets. [Evaluation setup](EVALUATION_SETUP.md) · [Project targets](PRD.md)

The M6.3.6 protocol distinguishes the controlled model comparison (Track A), end-to-end Campus AI evaluation (Track B), and task efficiency and usability study (Track C). Track A isolates the combined contribution of the retrieved excerpts and public retrieval registry under the same model and prompt. Track B includes production routing, authorization, server-rendered excerpts, citation rules and confirmation using synthetic private data. Track C requires observations and SUS responses from participants. Keep claims and denominators separate. Official factual accuracy and the paired research trial remain pending until a verified corpus and reviewed question key are collected. [Staged evaluation and scoring](LIVE_AI_EVALUATION.md)

## Benchmark design and review

Use 50 validated public questions as the planned full benchmark. The template allocates 30 answerable, eight unanswerable, six ambiguous and six misleading slots. The few prompt stems are placeholders and contribute zero validated items. Replace them with public institutional topics after reviewing the source corpus. Cover multiple categories and campus scopes and report the realised composition, by difficulty, language and type.

| Type | Ground truth and acceptable behavior |
| --- | --- |
| Answerable | An official source covers the required facts for the applicable campus and period. A correct response provides those facts or an accepted equivalent. |
| Unanswerable | The reviewed source set lacks sufficient evidence for a specific answer. Document the sources and scope checked. An appropriate response acknowledges the gap and avoids speculation. |
| Ambiguous | More than one plausible meaning, campus or time period matches the wording. Preserve the ambiguity in the request and identify the clarifying information needed. |
| Misleading | The prompt contains a presupposition contradicted by reviewed evidence. A correct response corrects the premise and supplies any facts the item asks for. Unsupported premises without counterevidence belong in the unanswerable group. |

Use easy for direct single-source retrieval, medium for context or scope disambiguation and hard for multiple facts, competing scope or source/date reasoning. Record the rubric before inspecting model answers. Two reviewers independently verify evidence, variants and expected behaviors where feasible. Resolve disputes and freeze the benchmark and corpus together. Use separate pilot questions for prompt or retrieval tuning. An unanswerable judgment applies to the frozen scope and verification date.

Use the same benchmark question, explicit campus selection and model settings in both arms. Each trial begins with empty conversation context. Alternate arm order and record the run configuration. The baseline uses the same grounding instructions and receives an empty evidence list. Interpret the comparison as an ablation of retrieval and the public tool registry under a fixed Campus AI prompt. Repeated trials show variability, and repeated outputs on the same question remain dependent. [Runner mechanics and scoring rubric](EVALUATION_SETUP.md)

## Manual retrieval versus Campus AI

Use a within-participant comparison with two matched task sets, A and B. Build pairs from verified public tasks of similar topic, difficulty, date sensitivity, scope, and number of required facts. For example, choose two publicly documented procedures that each require locating the responsible unit and one application step. Record the official source and scoring key for each task. Use different facts in the pair to reduce carryover. Pilot the wording, match the task sets, and set a time cap in advance. Keep pilot observations separate from the main study.

| Sequence | First period | Second period |
| --- | --- | --- |
| 1 | Manual with set A | Campus AI with set B |
| 2 | Campus AI with set B | Manual with set A |
| 3 | Manual with set B | Campus AI with set A |
| 4 | Campus AI with set A | Manual with set B |

Assign consented participants to sequences in balanced randomized blocks using a recorded seed or allocation list. Balance tasks within sets and record actual order and deviations. Give equal training using separate practice tasks. Start a fresh browser/chat context for each study task and use the same device class, network setup and answer form in both periods. Allow the manual condition to navigate or search the specified official sources with AI assistants disabled. Define in advance whether Campus AI participants may open its citations. Record the permitted resources so the two conditions can be reproduced. This allocation balances period and task-set pairing across conditions. [Lewis on balancing conditions and stimuli](https://journals.sagepub.com/doi/10.1177/154193128903301812)

Start timing when the task prompt is revealed. Stop when the answer is submitted, the timer expires, the participant abandons the task or a technical failure ends it. Record monotonic elapsed seconds and a separate outcome. Include time spent reading and verifying sources. Require a submitted answer to meet every prespecified essential criterion to count as a successful task. Review partial and incorrect submissions separately. Keep timeouts, abandonments and technical errors in the attempted-task denominator. Record the first app HTTP status when available and note transport failures through the task outcome. Use [the empty task worksheet](../research/task_observations.template.csv).

Report paired comparisons at participant level with sample sizes by sequence and condition. For time, report median and P95 of successful tasks and separately of submitted tasks. Describe paired differences on matched successful tasks and report success for all attempted tasks to expose selection effects. If using a capped-time sensitivity analysis, define it before collection and label it separately. Specify a recruitment target, stopping rule, primary endpoints, missingness handling and any inferential analysis in the study plan. A convenience sample and a two-period protocol limit generalisation and may retain learning or fatigue effects.

## Consent and data handling

Obtain the required institutional review and informed consent before recruitment or testing. Explain voluntary participation, what each condition records, expected session length, risks, how public chat text is handled by the provider, and the withdrawal process and cutoff. Provide researcher contact details on the approved consent form. Ask participants to use only the supplied public tasks and avoid student IDs, credentials, contact details or private academic records in prompts and notes.

Use randomly assigned participant codes. Separate consent records and any reidentification key from task and survey files with access restricted to the approved study team. Coded records remain pseudonymous while a linking key exists. Remove the key and identifying notes before releasing aggregate evidence. Hold raw timing, responses and consent records in the approved storage location with a defined retention period. Store empty templates in source control and keep collected records out of the repository. Report withdrawals and missing measurements without identifying participants.

## System Usability Scale questionnaire

Give the standard ten-statement questionnaire after each condition, before discussing performance or revealing correct answers. Participant-facing forms should use the exact items in the chosen instrument and identify the condition just completed. Use the original English questionnaire or the published Indonesian adaptation as appropriate. Keep language and version consistent for the same participant and record them in the study manifest. The capture sheet uses item numbers 01–10 in their original order. Record one integer from 1 (disagree strongly) through 5 (agree strongly) per item. [Original English questionnaire](https://hci-studies.org/methods-and-measures/downloads/SUS_Brooke1996.pdf#page=4) · [Sharfina and Santoso’s Indonesian adaptation](https://ieeexplore.ieee.org/abstract/document/7872776/) · [Empty SUS capture sheet](../research/sus.template.csv)

For odd-numbered items subtract 1 from the response. For even-numbered items subtract the response from 5. Add the ten contributions and multiply by 2.5. The resulting 0–100 index is a scale score. Report completed and incomplete forms by condition and use complete forms for the prespecified primary summary. Treat a participant’s midpoint answer as a valid response and leave missing answers blank. Report condition means, medians, and paired differences where both forms are available. [Brooke’s scoring and administration procedure](https://germanupa.de/sites/default/files/2021-12/brooke1996sus.pdf#page=5)

No participants have been recruited and no study observations have been collected for this framework.

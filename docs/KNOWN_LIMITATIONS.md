# Known limitations and risks

Stated plainly. Nothing below is hidden in the demo.

## AWS account restrictions (new account)
* CloudFront distributions are refused until AWS Support verifies the account; Bedrock returns "Operation not allowed"; CodeBuild concurrency is 0. Workarounds are in `docs/DEPLOYMENT.md`. The visible effect: the deployed site has no live partial captions (each utterance is uploaded when you stop speaking), and the LLM fallback is a self-hosted open model instead of Bedrock.

## Language and speech
* **Bedrock is blocked on this AWS account.** Every model returns `ValidationException: Operation not allowed`
  (account-level; Anthropic models also show `NOT_AUTHORIZED` because the use-case form has not been submitted).
  The guarded Bedrock fallback is implemented and deployed but inactive. Instead, a **self-hosted Qwen2.5-3B-Instruct**
  (llama.cpp sidecar in the same Fargate task, `llm-service/`) handles phrasings the lexicon can't: Amazon Translate
  gives it English, and its answer must pass the same amount and identity guards. On a 16-sentence benchmark in
  9 languages it is right 13/16 times; its misses end in a clarification or a keypad read-back, never a write.
  It adds about 2–5 s to those (rare) turns. Odia has no Amazon Translate support, so the model sees Odia text
  directly and is weaker there. Qwen2.5-3B is under the Qwen Research License (non-commercial), like the MMS voices.
* **Spoken end-to-end tests use synthetic speech**, not human speakers: Polly (hi/en) and MMS-TTS (others) audio
  is sent through Amazon Transcribe. Real voices, village noise and phone-quality microphones will be harder.
* **Names misheard by ASR.** With synthetic voices Transcribe heard ரேகா as "வேக", ਰੇਖਾ as "ਠੇਖਾ", રેખાએ as "તે ખાય".
  A lenient second matching tier recovers the first two; the Gujarati case falls back to "which member?".
  Transcribe custom vocabularies (member names + case-ending forms, all 11 languages, `scripts/vocab.py`) are live;
  they fix normally spoken names but not this synthetic-voice slur of રેખાએ.
  Every write is read back with the member's name, so a wrong match is caught before commit.
  Production fix: Transcribe custom vocabularies with member names per language.
* **One-word answers** ("हाँ", "ହଁ") are often too short for language identification. Recognition is locked to the
  session language while a yes/no/amount is expected, and the keypad always works.
* **Dialects** (Bhojpuri, Awadhi, Bundeli, regional Kannada/Telugu/Tamil) are not separately supported or validated.
* **Lexicons and UI strings for 11 languages were written for this project and need native-speaker review**,
  especially Odia, Punjabi, Malayalam and Gujarati financial phrasing.
* **TTS licence:** Meta MMS-TTS is CC-BY-NC-4.0, acceptable for a competition demo, **not for commercial use**.
  The commercial path is AI4Bharat Indic Parler-TTS (Apache-2.0) on a GPU task (higher cost and latency).
  MMS voices are intelligible but robotic compared with Polly neural.

## Product and security
* **Simulated call.** Browser-based call simulator, clearly disclosed; no PSTN. The WebSocket protocol mirrors what a
  telephony bridge (e.g. an authorised Indian provider via Amazon Chime SDK / Connect) would send.
* **Authentication.** Members authenticate with a 4-digit PIN (keypad, salted hash). Session tokens protect each call.
  Amazon Cognito for secretaries and federation admins is **not implemented**; the dashboard is read-only and shows
  fictional demo data only. Production must put Cognito (or IAM Identity Center) in front of `/api/groups/*`.
* **Single group, single task.** One demo group, one Fargate task (no autoscaling). Fine for the demo.
* **Offline-first sync, LokOS integration, real telephony and Step Functions workflows** (P2) are not built.
* **Demo reset** endpoint is open so mentors can restart the scenario; it only touches the fictional demo group.

## Financial model simplifications
* Interest: flat 2 % per month on the outstanding principal, charged at most once per meeting month.
* Loan limit: 3 × the member's savings and ≤ 90 % of cash on hand; one active loan per member.
* Approval is a spoken group decision recorded by the secretary, not an individual member-by-member vote.

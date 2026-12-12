# Architecture

```mermaid
flowchart LR
  subgraph Browser["Browser (phone-call simulator / dashboard)"]
    MIC["Mic → AudioWorklet<br/>16 kHz PCM"] --> WS
    UI["React + Tailwind<br/>11-language UI"]
    KP["Keypad (DTMF-style)<br/>language-independent"]
  end
  WS["WebSocket /ws/call"] --> CF
  UI --> CF
  KP --> WS
  CF["Amazon CloudFront<br/>HTTPS, SPA + /api + /ws"] -->|X-Origin-Verify| ALB["Application Load Balancer<br/>(CloudFront prefix list only)"]
  CF --> S3["S3 (OAC)<br/>static site"]
  ALB --> API

  subgraph Fargate["ECS Fargate task (ap-south-1)"]
    API["FastAPI<br/>Conversation State Manager"]
    TTS2["Indic TTS sidecar<br/>Meta MMS-TTS (VITS) × 9 languages"]
    LLM["LLM sidecar (llama.cpp)<br/>Qwen2.5-3B-Instruct GGUF"]
  end

  API -->|PCM stream, constrained LID| TR["Amazon Transcribe Streaming<br/>11 locales"]
  API -->|hi-IN, en-IN| POLLY["Amazon Polly<br/>Kajal (neural)"]
  API -->|kn te ta bn gu ml mr or pa| TTS2
  API -.->|only when lexicon unsure;<br/>amount + identity guards| BR["Amazon Bedrock<br/>Claude Haiku 4.5 (in.* profile)"]
  API -.->|if Bedrock unavailable;<br/>English via Amazon Translate;<br/>same guards| LLM
  API --> DDB[("DynamoDB single table<br/>KMS CMK, PITR")]
  SM["Secrets Manager"] --> API
  EB["EventBridge (hourly)"] --> L["Lambda: audit-chain verifier"] --> DDB
  L --> CW["CloudWatch metric + alarm → SNS email"]
  CT["CloudTrail (multi-region)"]
  B["AWS Budgets alerts"]
```

## Request path for one spoken transaction

```
"ರೇಖಾ ನೂರು ರೂಪಾಯಿ ಉಳಿತಾಯ ಜಮಾ ಮಾಡಿದರು"            (secretary speaks Kannada)
  │  AudioWorklet → 100 ms PCM frames → WebSocket
  ▼
Amazon Transcribe Streaming  locked to the selected language, custom vocabulary bolbahi-<locale>
  │  "ರೇಖಾ ನೂರು ರೂಪಾಯಿ …"  locale=kn-IN, confidence 0.9
  ▼
Text Normalisation  NFC · native digits → ASCII · ZWJ strip · ₹/৳/Rs markers
  ▼
Number grammar (union of 11 packs)  ನೂರು → Fraction(100) → 10000 paise     (no floats)
Name resolver (script-independent skeletons)  ರೇಖಾ → "reka" → m01
Lexicon intent  ಉಳಿತಾಯ/ಜಮಾ → RECORD_SAVING
  ▼
Deterministic validation  member exists · amount > 0 · meeting open · ceiling
  ▼
READ_BACK in the session language (display ₹100, speech "ನೂರು ರೂಪಾಯಿ")
  ▼  "ಹೌದು, ಸರಿ"  (recognition locked to kn-IN while awaiting a short answer)
COMMIT  TransactWriteItems: TXN + meeting + AUDIT event + AUDITHEAD(seq, hash) + IDEMP key
  ▼
Reply audio: self-hosted MMS-TTS (Kannada) → WAV → browser
```

## Components (PRD part 6)

| Component | Code |
|---|---|
| Language Registry | `backend/app/lang/registry.py`, `backend/app/lang/packs/*.json` |
| ASR Provider Adapter + Language Identification | `backend/app/voice/asr.py`, `backend/app/main.py::_asr_options` |
| Text Normalisation | `backend/app/lang/numbers.py::normalize` |
| Financial Lexicon Registry | `packs/*.json` → `keywords`, `numbers`, `currency`, `purposes` |
| Intent Extraction | `backend/app/nlu/intent.py` (deterministic), `backend/app/nlu/bedrock.py` and `backend/app/nlu/local_llm.py` (guarded LLM fallbacks: Bedrock, else self-hosted) |
| Deterministic Financial Engine | `backend/app/engine/ledger.py` (language-neutral, integer paise) |
| Localisation Service | `packs/*.json → messages`, `frontend/src/lib/i18n.ts` |
| TTS Provider Adapter | `backend/app/voice/tts.py`, `tts-service/app.py` |
| Conversation State Manager | `backend/app/conversation.py` (durable, resumable) |

## Data model (single DynamoDB table `bolbahi`)

| PK | SK | Entity |
|---|---|---|
| `GROUP#g` | `META` | Group: name in 11 scripts, default + enabled languages, financial configuration |
| `GROUP#g` | `MEMBER#m` | Member: names per locale, aliases, PIN hash, role |
| `GROUP#g` | `TXN#<ts>#<id>` | Transaction: `amount_paise`, type, member, meeting, `source_language`, `original_transcript_reference`, `audit_hash` |
| `GROUP#g` | `LOAN#<id>` | Loan: principal, months, rate (bps), status, EMI |
| `GROUP#g` | `MEETING#<id>` | Meeting: attendance, cash counts, reconciliation status, seal hash, receipt |
| `GROUP#g` | `AUDITHEAD` / `AUDIT#<seq>` | Hash-chained audit events (`previous_hash`, `event_hash`, `language`, actor) |
| `SESSION#s` | `STATE` | VoiceSession: interaction language, detected language, `language_switch_history`, pending workflow |
| `SESSION#s` | `TURN#<ts>#<n>` | Transcript: `original_text` (never overwritten), `normalised_text`, `detected_locale`, confidence |
| `IDEMP#k` | `META` | Idempotency key: a confirmed transaction can never be written twice |

Group isolation: every ledger read/write is scoped by the `GROUP#` partition; there is no cross-group query path.
